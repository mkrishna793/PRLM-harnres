"""RLB 3.2. Versioned, data-only problem descriptions. No generated Python or unpickling."""

from copy import deepcopy
from graphlib import TopologicalSorter
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

if __package__:
    from . import rpl_math as m, rpl_ops as ops, studio
else:
    import rpl_math as m, rpl_ops as ops, studio

need = m.require
VERSION = "3.2"
MAX_GRAPH = 4_000_000
SECTIONS = "nodes operations cases limits objectives references coverage notes envelopes scope conflicts".split()


def _text(s, n=500):
    need(
        isinstance(s, str) and s.strip() and len(s) <= n and "\x00" not in s,
        "expected nonempty bounded text",
    )
    return s.strip()


def _finite(x):
    m.number(x)
    return x


def _plain(x):
    raw = m.encode(x)
    need(len(raw.encode()) <= MAX_GRAPH, "graph byte limit reached")
    return json.loads(raw)


def _distinct(items):
    need(
        isinstance(items, (tuple, list)) and 0 < len(items) <= 10000,
        "bounded nonempty choices required",
    )
    values = list(map(_finite, items))
    need(len(values) == len(set(values)), "duplicate choice")
    return values


def _hash(p):
    p = Path(p)
    need(p.is_file() and not p.is_symlink(), "source file missing or linked")
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _normalize(t):
    return " ".join(t.split()).casefold()


def _excerpt(p, clause, quote):
    """Fail closed on unmatched files, ambiguous headings or unsupported locators."""
    q = _normalize(quote)

    def exact(line):
        left = (
            r"(?<![\w.,+\-])"
            if q[0].isdigit()
            else (r"(?<!\w)" if q[0].isalnum() else "")
        )
        right = r"(?![\w/*^])" if q[-1].isalnum() else ""
        return bool(re.search(left + re.escape(q) + right, _normalize(line)))

    if p.suffix.lower() in (".md", ".txt", ".csv", ".tsv"):
        need(p.stat().st_size <= 8_000_000, "split large text into attributed excerpts")
        lines = p.read_text(encoding="utf-8-sig").splitlines()
        if re.fullmatch(r"line:[1-9]\d*", clause):
            i = int(clause[5:]) - 1
            need(i < len(lines) and exact(lines[i]), "quote absent at specified line")
            return
        prefix = r"^\s*(?:#+\s*|§\s*)?" + re.escape(clause) + r"(?=$|[\s:;,)\t])"
        hits = [line for line in lines if re.search(prefix, line, re.I) and exact(line)]
        need(len(hits) == 1, "missing or ambiguous clause and quote")
        return
    if __package__:
        from . import assurance32 as a
    else:
        import assurance32 as a
    sections = a.inventory([p], implicit=True)["sections"].get(str(p), {})
    text = sections.get(clause, "")
    need(exact(text), "source excerpt not found in indexed clause")


def _evidence(row):
    p = Path(row["path"])
    need(_hash(p) == row["digest"], "source revision changed: " + p.name)
    _excerpt(p, row["clause"], row["quote"])
    if "value" in row:
        # Require a literal measured quantity, including magnitude and unit on the same line.
        pattern = r"(?<![\w.,+\-])([+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+\-]?\d+)?)"
        if row["unit"] != "1":
            pattern += r"\s*" + re.escape(row["unit"]) + r"(?![\w/*^])"
        else:
            pattern += r"(?![\w.])"
            known = "|".join(re.escape(u) for u in m.U if u != "1")
            pattern += r"(?!\s*(?:" + known + r"|%)(?!\w))"
        need(
            any(float(x) == row["value"] for x in re.findall(pattern, row["quote"])),
            "value and unit must be quoted together in source units",
        )
    need(
        row.get("role") in ("governing", "alternative", "rejected", "context"),
        "invalid source role",
    )
    if row["role"] in ("rejected", "alternative"):
        _text(row.get("reason"))


def understand(task, *, requirements=None):
    """Use a reviewed brief or supply an explicit mapping of mandatory requirement IDs."""
    task = _text(task, 200000)
    if requirements is None:
        terms = r"\b(shall|must|required|maximum|minimum|limit|at least|at most|provide|submit|exclude|prohibit|include|report|deliver|do not|never)\b|[≤≥<>]"
        hits = [s.strip() for s in task.splitlines() if re.search(terms, s, re.I)]
        requirements = {f"r{i + 1}": s for i, s in enumerate(hits or [task])}
    need(
        isinstance(requirements, dict) and 0 < len(requirements) <= 2000,
        "review the task requirements",
    )
    return Problem(
        dict(
            version=VERSION,
            task=task,
            requirements={m.name(k): _text(v, 200000) for k, v in requirements.items()},
            **{k: {} for k in SECTIONS},
        )
    )


class Problem:
    """Revisioned graph. A private branch carries a copy of the common ancestor."""

    def __init__(self, data):
        self._d = _plain(data)
        self._base = None
        self._cache = {}
        self._compiled = None
        self._history = []

    @property
    def revision(self):
        return m.digest(self._d)

    def describe(self):
        return deepcopy(self._d)

    def _put(self, section, key, obj):
        key = m.name(key)
        need(key not in self._d[section], "already defined: " + key)
        self._d[section][key] = _plain(obj)
        self._compiled = None
        return self

    def source(
        self,
        key,
        path,
        clause,
        quote,
        value=None,
        unit="1",
        *,
        role="governing",
        reason="",
    ):
        p = Path(path).absolute()
        spec = dict(
            kind="source",
            path=str(p),
            digest=_hash(p),
            clause=_text(clause, 160),
            quote=_text(quote, 1800),
            role=role,
            reason=reason,
        )
        if value is not None:
            m.unit(unit)
            spec.update(value=_finite(value), unit=unit)
        _evidence(spec)
        return self._put("nodes", key, spec)

    def input(self, key, value, unit, *, reason):
        m.unit(unit)
        return self._put(
            "nodes",
            key,
            dict(kind="input", value=_finite(value), unit=unit, reason=_text(reason)),
        )

    def choices(self, key, values, unit, *, reason):
        m.unit(unit)
        return self._put(
            "nodes",
            key,
            dict(
                kind="choice",
                options=_distinct(values),
                unit=unit,
                reason=_text(reason),
            ),
        )

    def case(self, name, **inputs):
        return self._put(
            "cases", name, {m.name(k): _finite(v) for k, v in inputs.items()}
        )

    def assume(self, **conditions):
        for k, v in conditions.items():
            self._put("scope", k, _text(v))
        return self

    def assume_for(self, key, *, method=None, **conditions):
        """Declare local preconditions for this calculation or one of its dependencies."""
        node = self._d["nodes"].get(key)
        need(node and node["kind"] == "operation", "conditions require a derived node")
        method = node["method"] if method is None else m.name(method)
        guards = studio._GUARDS.get(method, {})
        need(
            conditions and conditions.keys() <= guards.keys(),
            "unknown condition for " + method,
        )
        scopes = deepcopy(node.get("conditions", {}))
        local = scopes.setdefault(method, {})
        need(not conditions.keys() & local.keys(), "condition already defined")
        local.update({k: _text(v) for k, v in conditions.items()})
        node["conditions"] = _plain(scopes)
        self._compiled = None
        return self

    def define(
        self, name, ports, unit, expr, examples, *, scope, ranges=None, output=None
    ):
        return self._put(
            "operations",
            name,
            dict(
                name=name,
                ports=list(ports.items()),
                unit=unit,
                expr=expr,
                scope=_text(scope),
                examples=examples,
                ranges=ranges or {},
                output=output or name,
            ),
        )

    def derive(self, key, method, **wires):
        return self._put(
            "nodes",
            key,
            dict(
                kind="operation",
                method=m.name(method),
                inputs={m.name(k): m.name(v) for k, v in wires.items()},
            ),
        )

    def select(self, key, *options, mode, reason):
        """Retain every operand, even the rejected ones, for documentation."""
        need(
            mode in ("min", "max") and len(set(options)) == len(options) >= 2,
            "select min/max over distinct operands",
        )
        return self._put(
            "nodes",
            key,
            dict(kind="select", options=list(options), mode=mode, reason=_text(reason)),
        )

    def limit(self, key, left, relation, right, *, stage="exact"):
        need(
            relation in ("<=", ">=", "==", "<", ">") and stage in ("screen", "exact"),
            "invalid constraint",
        )
        return self._put(
            "limits",
            key,
            dict(left=m.name(left), op=relation, right=m.name(right), stage=stage),
        )

    def objective(self, key, mode="min"):
        need(mode in ("min", "max"), "objective sense")
        return self._put("objectives", key, mode)

    def reference(self, key, cases, *, method, rtol=1e-7, atol=1e-10):
        need(isinstance(cases, dict) and cases, "independent observations required")
        need(0 <= m.number(rtol) < 1 and m.number(atol) >= 0, "invalid tolerances")
        return self._put(
            "references",
            key,
            dict(cases=cases, method=_text(method), rtol=rtol, atol=atol),
        )

    def envelope(self, key, pairs, *, mode=None, reason="", reported=None):
        """Each pair names a demand and capacity. Different interpretations must be resolved."""
        need(mode in ("paired", "envelope", None), "unknown envelope convention")
        need(isinstance(pairs, (tuple, list)) and pairs, "supply demand/capacity pairs")
        return self._put(
            "envelopes",
            key,
            dict(pairs=pairs, mode=mode, reason=reason, reported=reported),
        )

    def cover(self, requirement, *links):
        need(bool(links), "requirement needs evidence")
        return self._put("coverage", requirement, links)

    def conflict(self, key, *alternatives):
        need(
            len(set(alternatives)) == len(alternatives) >= 2,
            "provide competing source keys",
        )
        return self._put(
            "conflicts",
            key,
            dict(options=list(alternatives), winner=None, authority=None, reason=""),
        )

    def resolve(self, key, winner, *, authority, reason):
        c = self._d["conflicts"][key]
        need(winner in c["options"], "winner must be a declared alternative")
        return self.revise(
            key,
            section="conflicts",
            winner=winner,
            authority=m.name(authority),
            reason=_text(reason),
        )

    def interpretation(self, key, claim, *, evidence, reason):
        return self._put(
            "notes",
            key,
            dict(claim=_text(claim), evidence=list(evidence), reason=_text(reason)),
        )

    def branch(self):
        other = Problem(self._d)
        other._base = self.revision
        other._cache = self._cache.copy()
        return other

    def revise(self, key, *, section="nodes", **changes):
        need(section in SECTIONS and key in self._d[section], "unknown definition")
        row = self._d[section][key]
        need(
            isinstance(row, dict) and changes.keys() <= row.keys(),
            "unknown revision field",
        )
        need(
            not (section == "nodes" and row["kind"] in ("source", "study")),
            "rebind a source explicitly",
        )
        need("kind" not in changes, "cannot change kind in place")
        self._d[section][key] = _plain({**row, **changes})
        self._compiled = None
        return self

    def rebind(self, key, *args, **kwargs):
        need(self._d["nodes"][key]["kind"] == "source", "rebind requires a source")
        scratch = self.branch()
        del scratch._d["nodes"][key]
        scratch.source(key, *args, **kwargs)
        self._d = scratch._d
        self._compiled = None
        return self

    def merge(self, other):
        need(
            other._base is not None and other._base == self.revision,
            "stale or unrelated branch",
        )
        other.validate(strict=True)
        previous = self.revision
        self._d = deepcopy(other._d)
        self._compiled = None
        self._cache = other._cache.copy()
        self._history.append(dict(parent=previous, revision=self.revision))
        return self

    def _plan(self):
        data = self._d
        fns = ops.compile_all(data["operations"])
        keys = [
            k
            for section in ("nodes", "limits", "notes", "envelopes")
            for k in data[section]
        ]
        need(len(keys) == len(set(keys)) <= 2048, "duplicated key or graph too large")
        deps = {}
        nodes = data["nodes"]
        inactive = set()
        winners = set()
        for key, c in data["conflicts"].items():
            need(
                c.get("winner") in c["options"]
                and c.get("authority")
                and _text(c.get("reason")),
                "unresolved competing sources: " + key,
            )
            need(
                nodes[c["authority"]].get("role") == "governing",
                "resolution needs governing evidence",
            )
            need(
                all(nodes[v]["kind"] == "source" for v in c["options"]),
                "only sources may be compared",
            )
            need(
                nodes[c["winner"]].get("role") == "governing",
                "choose a governing source",
            )
            inactive.update(set(c["options"]) - {c["winner"]})
            winners.update([c["winner"], c["authority"]])
        need(not inactive & winners, "contradictory source precedence")
        for k, n in nodes.items():
            m.name(k)
            if n["kind"] == "operation":
                dep = list(n["inputs"].values())
            elif n["kind"] == "select":
                need(
                    n["mode"] in ("min", "max")
                    and len(set(n["options"])) == len(n["options"]) >= 2,
                    "bad selection",
                )
                _text(n["reason"])
                dep = n["options"]
            else:
                need(
                    n["kind"] in ("input", "source", "choice", "study"), "unknown node"
                )
                dep = []
            need(set(dep) <= nodes.keys(), "undefined input on " + k)
            deps[k] = tuple(dep)
        order = tuple(TopologicalSorter(deps).static_order())
        units = {}
        for k in order:
            n = nodes[k]
            for p in deps[k]:
                need(
                    p in units
                    and p not in inactive
                    and nodes[p].get("role")
                    not in ("rejected", "context", "alternative"),
                    "unusable operand " + p,
                )
            if n["kind"] == "operation":
                fn = fns[n["method"]]
                need(
                    fn.ports.keys() == n["inputs"].keys(),
                    "missing or extra input on " + k,
                )
                for port, u in fn.ports.items():
                    m.convert(1, units[n["inputs"][port]], u)
                pending = [fn.key]
                seen = set()
                scopes = n.get("conditions", {})
                need(isinstance(scopes, dict), "invalid conditions on " + k)
                while pending:
                    method = pending.pop()
                    if method in seen:
                        continue
                    seen.add(method)
                    pending.extend(fns[method].deps)
                    local = scopes.get(method, {})
                    guards = studio._GUARDS.get(method, {})
                    need(
                        isinstance(local, dict) and local.keys() <= guards.keys(),
                        "unknown condition on " + k,
                    )
                    for field, val in guards.items():
                        need(
                            local.get(field, data["scope"].get(field)) == val,
                            "confirm "
                            + field
                            + "="
                            + val
                            + " for "
                            + method
                            + " on "
                            + k,
                        )
                need(
                    scopes.keys() <= seen,
                    "conditions refer to unrelated method on " + k,
                )
                units[k] = fn.spec["unit"]
            elif n["kind"] == "select":
                units[k] = units[deps[k][0]]
                for j in deps[k]:
                    m.convert(1, units[j], units[k])
            elif n["kind"] != "source" or "value" in n:
                units[k] = n["unit"]
                m.unit(units[k])
                if n["kind"] == "choice":
                    _distinct(n["options"])
                else:
                    _finite(n["value"])
                if n["kind"] != "source":
                    _text(n["reason"])
        for k, v in data["cases"].items():
            for name, x in v.items():
                need(nodes[name]["kind"] == "input", "case must change a named input")
                _finite(x)
        for k, r in data["limits"].items():
            need(
                r["op"] in ("<=", ">=", "==", "<", ">")
                and r["stage"] in ("screen", "exact"),
                "invalid limit",
            )
            for p in (r["left"], r["right"]):
                need(
                    p not in inactive
                    and nodes[p].get("role")
                    not in ("rejected", "context", "alternative"),
                    "non-governing bound",
                )
            m.convert(1, units[r["left"]], units[r["right"]])
        for k, v in data["objectives"].items():
            need(
                k in units
                and k not in inactive
                and nodes[k].get("role", "governing") == "governing"
                and v in ("min", "max"),
                "invalid objective",
            )
        cases = data["cases"] or {"base": {}}
        for k, v in data["references"].items():
            need(
                k in units and set(v["cases"]) == set(cases),
                "supply every case for reference " + k,
            )
            _text(v["method"])
            need(
                0 <= m.number(v["rtol"]) < 1 and m.number(v["atol"]) >= 0,
                "invalid reference tolerance",
            )
            for val, unit in v["cases"].values():
                m.convert(val, unit, units[k])
        for k, v in data["envelopes"].items():
            u = units[v["pairs"][0][0]]
            for a, b in v["pairs"]:
                for p in (a, b):
                    m.convert(1, units[p], u)
                    need(
                        p not in inactive
                        and nodes[p].get("role")
                        not in ("rejected", "context", "alternative"),
                        "inactive envelope operand",
                    )
        for k, c in data["notes"].items():
            need(
                c["evidence"]
                and all(nodes[v]["kind"] == "source" for v in c["evidence"]),
                "unattributed interpretation",
            )
            _text(c["claim"])
            _text(c["reason"])
        need(
            nodes and data["requirements"].keys() == data["coverage"].keys(),
            "uncovered or unknown requirements",
        )
        for key, links in data["coverage"].items():
            need(links and set(links) <= set(keys), "unresolved links for " + key)
            need(
                any(
                    l not in nodes
                    or (
                        l not in inactive
                        and nodes[l].get("role", "governing") == "governing"
                    )
                    for l in links
                ),
                "only excluded evidence for " + key,
            )
        return dict(order=order, deps=deps, units=units, functions=fns, cases=cases)

    def validate(self, *, strict=False):
        issues = []
        try:
            if any(n.get("kind") == "study" for n in self._d["nodes"].values()):
                if __package__:
                    from . import rlb
                else:
                    import rlb
                rlb.check_binding(self)
            need(self._d["version"] in (VERSION, "3.1", "3.0"), "incompatible problem version")
            _plain(self._d)
            for k, n in self._d["nodes"].items():
                if n["kind"] == "source":
                    _evidence(n)
            self._compiled = self._plan()
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            OSError,
            RecursionError,
        ) as e:
            self._compiled = None
            issues.append(str(e)[:260] or type(e).__name__)
        if strict and issues:
            raise ValueError(issues[0])
        return dict(
            ok=not issues,
            issues=issues,
            revision=self.revision,
            uncovered=sorted(
                self._d["requirements"].keys() - self._d["coverage"].keys()
            ),
        )

    def affected(self, *keys):
        """Return only descendants and reporting dependencies of a proposed change."""
        self.validate(strict=True)
        need(set(keys) <= self._d["nodes"].keys(), "specify existing dependencies")
        changed = set(keys)
        for k in self._compiled["order"]:
            if changed.intersection(self._compiled["deps"][k]):
                changed.add(k)
        limits = {
            k for k, r in self._d["limits"].items() if {r["left"], r["right"]} & changed
        }
        env = {
            k
            for k, r in self._d["envelopes"].items()
            if any(changed.intersection(pair) for pair in r["pairs"])
        }
        impacted = changed | limits | env
        return dict(
            nodes=sorted(changed),
            limits=sorted(limits),
            envelopes=sorted(env),
            requirements=sorted(
                k for k, v in self._d["coverage"].items() if impacted.intersection(v)
            ),
            references=sorted(self._d["references"].keys() & changed),
        )

    def context(self, *, focus=(), chars=1400):
        need(128 <= chars <= 32000, "context limit 128..32000")
        keys = list(
            dict.fromkeys([*focus, *self._d["requirements"], *self._d["nodes"]])
        )
        visible = {}
        for key in keys:
            item = next(
                (
                    self._d[t][key]
                    for t in ["requirements", *SECTIONS]
                    if key in self._d[t]
                ),
                None,
            )
            if item is not None:
                value = m.encode(item)
                if len(m.encode({**visible, key: value[:240]})) <= chars:
                    visible[key] = value[:240]
        return dict(
            revision=self.revision, items=visible, omitted=len(keys) - len(visible)
        )

    def explain(self, key):
        self.validate(strict=True)
        deps = self._compiled["deps"]
        need(key in deps, "specify node")
        found = set()
        stack = [key]
        while stack:
            k = stack.pop()
            if k not in found:
                found.add(k)
                stack.extend(deps[k])
        return {
            k: deepcopy(self._d["nodes"][k])
            for k in self._compiled["order"]
            if k in found
        }

    def save(self, path):
        self.validate(strict=True)
        protect(self, path)
        body = dict(data=self._d, ancestor=self._base, history=self._history[-64:])
        atomic(path, m.encode(dict(**body, digest=m.digest(body))).encode())

    @classmethod
    def restore(cls, path):
        need(Path(path).stat().st_size <= MAX_GRAPH + 64000, "oversize checkpoint")
        data = json.loads(Path(path).read_bytes())
        signature = data.pop("digest", None)
        need(m.digest(data) == signature, "changed checkpoint")
        g = cls(data["data"])
        g._base = data.get("ancestor")
        g.validate(strict=True)
        g._history = data["history"]
        return g


def protect(g, path):
    need(
        all(
            Path(n["path"]).resolve() != Path(path).resolve()
            for n in g._d["nodes"].values()
            if n["kind"] == "source"
        ),
        "cannot overwrite evidence",
    )


def atomic(path, content):
    dest = Path(path)
    need(not dest.is_symlink(), "destination is a symlink")
    fd, name = tempfile.mkstemp(dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, dest)
    finally:
        Path(name).unlink(missing_ok=True)


def formulate(problem):
    return problem.validate()


def define(problem, *args, **kwargs):
    if args:
        return problem.define(*args, **kwargs)
    problem.validate(strict=True)
    return problem
