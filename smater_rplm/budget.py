"""Project-wide accounting. A ticket identifies one billable action across retries."""

import json
from contextlib import nullcontext

from .db import Database, canonical

_UNITS = ("tokens", "cost_micros", "calls")
_DDL = """
CREATE TABLE IF NOT EXISTS budget_units (
    unit TEXT PRIMARY KEY, cap INTEGER NOT NULL, protected INTEGER NOT NULL,
    spent INTEGER NOT NULL DEFAULT 0, held INTEGER NOT NULL DEFAULT 0,
    ordinary INTEGER NOT NULL DEFAULT 0,
    CHECK (spent >= 0 AND held >= 0 AND spent + held <= cap),
    CHECK (ordinary >= 0 AND ordinary <= cap - protected)
);
CREATE TABLE IF NOT EXISTS budget_tickets (
    ticket TEXT PRIMARY KEY, maximum TEXT NOT NULL, finish INTEGER NOT NULL,
    actual TEXT
);
"""


class BudgetExceeded(RuntimeError):
    """At least one requested resource exceeds its remaining allowance."""


def _amounts(values):
    if not isinstance(values, dict) or values.keys() - set(_UNITS):
        raise ValueError(f"expected a resource mapping with keys from {_UNITS}")
    if any(type(v) is not int or not 0 <= v < 2**63 for v in values.values()):
        raise ValueError("resources must be nonnegative signed 64-bit integers")
    return {u: values.get(u, 0) for u in _UNITS}


def _ticket_id(ticket):
    if not isinstance(ticket, str) or not ticket.strip():
        raise ValueError("ticket must be a nonempty string")


class Budget:
    """Each action's actual usage replaces its hold. Ordinary work cannot
    consume the protected slice, while finish work can use any remaining funds.
    Pass a coordinator transaction to couple the receipt to a job transition.
    """

    def __init__(self, db: Database, limits: dict, reserve: dict | None = None):
        self.db = db
        limits = _amounts(limits)
        reserve = _amounts({} if reserve is None else reserve)
        if any(reserve[u] > limits[u] for u in _UNITS):
            raise ValueError("finish reserve exceeds limits")
        db.initialize(_DDL)
        with db.tx() as conn:
            if conn.execute("SELECT 1 FROM budget_units LIMIT 1").fetchone():
                prior = self.status(conn=conn)
                if prior["limits"] != limits or prior["reserve"] != reserve:
                    raise ValueError("budget configuration differs from this project")
            else:
                conn.executemany(
                    "INSERT INTO budget_units(unit, cap, protected) VALUES (?,?,?)",
                    [(u, limits[u], reserve[u]) for u in _UNITS],
                )
                db.event(conn, "budget.created", {"limits": limits, "reserve": reserve})

    def _tx(self, conn):
        if conn is None:
            return self.db.tx()
        if not conn.in_transaction:
            raise ValueError("an active coordinator transaction is required")
        return nullcontext(conn)

    def status(self, *, conn=None) -> dict:
        with self._tx(conn) as cx:
            rows = cx.execute("SELECT * FROM budget_units").fetchall()
        result = {
            name: {r["unit"]: r[col] for r in rows}
            for name, col in (
                ("limits", "cap"), ("reserve", "protected"),
                ("spent", "spent"), ("outstanding", "held"),
            )
        }
        result["available"] = {
            r["unit"]: min(
                r["cap"] - r["spent"] - r["held"],
                r["cap"] - r["protected"] - r["ordinary"],
            )
            for r in rows
        }
        return result

    def reserve(self, ticket: str, maximum: dict, *, finish=False, conn=None):
        """Reserve a hard upper bound before dispatch. Exact retries are no-ops."""
        _ticket_id(ticket)
        if type(finish) is not bool:
            raise ValueError("finish must be boolean")
        maximum = _amounts(maximum)
        encoded = canonical(maximum)
        with self._tx(conn) as cx:
            old = cx.execute(
                "SELECT maximum, finish FROM budget_tickets WHERE ticket=?", (ticket,)
            ).fetchone()
            if old is not None:
                if old["maximum"] != encoded or old["finish"] != finish:
                    raise ValueError("ticket reused with different terms")
                return
            state = self.status(conn=cx)
            for u, requested in maximum.items():
                free = state["available"][u]
                if finish:
                    free = state["limits"][u] - state["spent"][u] - state["outstanding"][u]
                if requested > free:
                    raise BudgetExceeded(f"{ticket}: requested {requested} {u}, {free} free")
            cx.execute(
                "INSERT INTO budget_tickets(ticket,maximum,finish) VALUES (?,?,?)",
                (ticket, encoded, finish),
            )
            cx.executemany(
                "UPDATE budget_units SET held=held+?, ordinary=ordinary+? WHERE unit=?",
                [(n, 0 if finish else n, u) for u, n in maximum.items()],
            )
            self.db.event(cx, "budget.reserved", {
                "ticket": ticket, "maximum": maximum, "finish": finish,
            })

    def settle(self, ticket: str, actual: dict, *, conn=None):
        """Settle once. An invalid receipt leaves its full reservation outstanding."""
        _ticket_id(ticket)
        actual = _amounts(actual)
        encoded = canonical(actual)
        with self._tx(conn) as cx:
            row = cx.execute(
                "SELECT * FROM budget_tickets WHERE ticket=?", (ticket,)
            ).fetchone()
            if row is None:
                raise KeyError(ticket)
            if row["actual"] is not None:
                if row["actual"] != encoded:
                    raise ValueError("ticket already settled with different usage")
                return
            bounds = json.loads(row["maximum"])
            if any(actual[u] > bounds[u] for u in _UNITS):
                raise ValueError("actual usage exceeds reserved maximum")
            cx.executemany(
                """UPDATE budget_units SET held=held-?, spent=spent+?,
                   ordinary=ordinary-? WHERE unit=?""",
                [(n, actual[u], 0 if row["finish"] else n - actual[u], u)
                 for u, n in bounds.items()],
            )
            cx.execute("UPDATE budget_tickets SET actual=? WHERE ticket=?", (encoded, ticket))
            self.db.event(cx, "budget.settled", {"ticket": ticket, "actual": actual})
