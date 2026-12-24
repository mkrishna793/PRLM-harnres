"""One private SQLite ledger per Kaggle account. All currency amounts are microUSD.

Rolling local limits and conservative historical balances may postpone a run
after Kaggle refills. Never expire an unanswered reservation automatically.
"""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

_DAY_NS = 86400 * 10**9


class Paused(RuntimeError):
    """No further inference is authorized by this ledger."""


def _amount(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError('expected a nonnegative integer amount or count')
    return value


def _name(run):
    if not isinstance(run,str) or not run.strip() or len(run)>512:
        raise ValueError('expected a bounded run identifier')
    return run


class Meter:
    def __init__(self,path:Path):
        self.path=Path(path).absolute()
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.path.is_symlink():
            raise ValueError('ledger path must not be a symlink')
        self.path.touch(mode=0o600,exist_ok=True)
        with self._locked() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS kaggle_charges(
                ticket TEXT NOT NULL UNIQUE, run TEXT NOT NULL,
                at_ns INTEGER NOT NULL, maximum INTEGER NOT NULL,
                daily_remaining INTEGER NOT NULL, monthly_remaining INTEGER NOT NULL,
                actual INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                cached_tokens INTEGER, note TEXT,
                state TEXT NOT NULL CHECK (state IN ('pending','overrun','paid','manual'))
            )""")

    @contextmanager
    def _locked(self):
        with closing(sqlite3.connect(self.path,timeout=15,isolation_level=None)) as c:
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            yield c
            c.commit()

    @staticmethod
    def _window(c, period, since):
        # Every earlier pre-request balance in the window bounds today's credit
        # after deducting that request and all newer charges. Taking the minimum
        # prevents reusing credit when Kaggle's balance is stale or rounded.
        row=c.execute(f"""SELECT coalesce(max(spend),0), min(remaining-spend) FROM (
              SELECT {period}_remaining AS remaining,
                     sum(actual) OVER (ORDER BY rowid DESC) AS spend
              FROM kaggle_charges WHERE at_ns>=?)""",(since,)).fetchone()
        return row[0],row[1]

    def reserve(self,run:str,*,maximum:int,quota:dict,daily:int,monthly:int,
                run_limit:int,floor:int)->str:
        _name(run)
        for v in (maximum,daily,monthly,run_limit):
            _amount(v,1)
        _amount(floor)
        if not isinstance(quota,dict):
            raise ValueError('missing live quota')
        balances={}
        for p in ('daily','monthly'):
            remaining=_amount(quota.get(p+'_remaining'))
            if remaining>_amount(quota.get(p+'_total')):
                raise ValueError('invalid quota balance')
            balances[p]=remaining
        with self._locked() as c:
            pending=c.execute("""SELECT ticket FROM kaggle_charges
                                 WHERE state IN ('pending','overrun') LIMIT 1""").fetchone()
            if pending:
                raise Paused('Unresolved Kaggle reservation '+pending[0])
            now=time.time_ns()
            if c.execute('SELECT 1 FROM kaggle_charges WHERE at_ns>?',(now,)).fetchone():
                raise Paused('Clock moved backwards')
            spent=c.execute('SELECT coalesce(sum(actual),0) FROM kaggle_charges WHERE run=?',
                            (run,)).fetchone()[0]
            if spent+maximum>run_limit:
                raise Paused('Run cap reached')
            for period,cap,days in [('daily',daily,1),('monthly',monthly,31)]:
                spent,old=self._window(c,period,now-days*_DAY_NS)
                if spent+maximum>cap:
                    raise Paused('Local '+period+' cap reached')
                available=balances[period] if old is None else min(old,balances[period])
                if maximum+floor>available:
                    raise Paused('Kaggle '+period+' reserve would be breached')
            ticket=uuid4().hex
            c.execute("""INSERT INTO kaggle_charges
                (ticket,run,at_ns,maximum,daily_remaining,monthly_remaining,state)
                VALUES(?,?,?,?,?,?,'pending')""",
                (ticket,run,now,maximum,balances['daily'],balances['monthly']))
        return ticket

    def settle(self,ticket:str,actual:int,*,input_tokens:int,output_tokens:int,
               cached_tokens:int=0):
        for v in (actual,input_tokens,output_tokens,cached_tokens):
            _amount(v)
        if cached_tokens>input_tokens:
            raise ValueError('cached tokens exceed input')
        with self._locked() as c:
            row=c.execute("SELECT maximum FROM kaggle_charges WHERE ticket=? AND state='pending'",
                          (ticket,)).fetchone()
            if not row:
                raise ValueError('no matching pending ticket')
            overrun=actual>row[0]
            c.execute("""UPDATE kaggle_charges SET state=?,actual=?,input_tokens=?,
                output_tokens=?,cached_tokens=?,at_ns=max(at_ns,?) WHERE ticket=?""",
                ('overrun' if overrun else 'paid',actual,input_tokens,output_tokens,
                 cached_tokens,time.time_ns(),ticket))
        if overrun:
            raise Paused('Maximum exceeded. Reconcile ticket '+ticket)

    def reconcile(self,ticket:str,actual:int,*,note:str):
        """Operator only. Use externally confirmed charges, never inferred expiry."""
        _amount(actual)
        if not isinstance(note,str) or not note.strip() or len(note)>512:
            raise ValueError('record a short non-secret reconciliation reason')
        with self._locked() as c:
            result=c.execute("""UPDATE kaggle_charges SET state='manual',actual=?,
                  note=?,at_ns=max(at_ns,?) WHERE ticket=? AND state IN ('pending','overrun')
                  AND (actual IS NULL OR actual<=?)""",
                  (actual,note,time.time_ns(),ticket,actual))
            if not result.rowcount:
                raise ValueError('invalid ticket or reconciliation amount')

    def summary(self,run:str)->dict:
        with self._locked() as c:
            row=c.execute("""SELECT count(*) calls,coalesce(sum(actual),0) spent_micros,
               coalesce(sum(CASE WHEN actual IS NULL THEN maximum ELSE 0 END),0) reserved_micros,
               coalesce(sum(input_tokens),0) input_tokens,coalesce(sum(output_tokens),0) output_tokens,
               coalesce(sum(cached_tokens),0) cached_tokens,
               count(CASE WHEN state='manual' THEN 1 END) reconciled,
               count(CASE WHEN state IN ('pending','overrun') THEN 1 END) pending,
               max(CASE WHEN state IN ('pending','overrun') THEN ticket END) pending_ticket
               FROM kaggle_charges WHERE run=?""",(_name(run),)).fetchone()
            return dict(row,run=run)
