"""Feasibility-first optimization over stated constraints in consistent units.

MILP solves use bounded HiGHS calls. An independent checker uses the decimal
representations of each returned scalar as exact rationals. Borderline floating
point solutions may be rejected, never promoted by a hidden feasibility slack.
Catalogue mode checks supplied simulation outputs without claiming to validate
the underlying physical simulation.
"""
import math
from fractions import Fraction

from .solver import _check, _interval, _label, _number

GUIDE = (
    'Minimize cost under all loads, consistent units. MILP {"c":[3,2],"bounds":[[0,4],[0,5]],'
    '"integrality":[1,0],"constraints":[{"a":[2,1],"min":7}],'
    '"scenarios":{"peak":[{"a":[1,2],"min":8}]},"incumbent":[4,5]}. '
    'integrality (1 integer), scenarios and incumbent optional. Rows use min/max. '
    'Continuous local search: set mode="polynomial" and add terms to objective or rows. '
    'Each term [coefficient,i,j,...] multiplies 2-4 zero-based variables including repeats, '
    'e.g. {"a":[0,0],"terms":[[1,0,1]],"min":4} means x0*x1>=4. Keep c and a. '
    'Or enumerate simulated alternatives {"limits":{"stress":{"max":9}},'
    '"cases":["hot"],"candidates":[{"id":"A","cost":5,"results":{"hot":{"stress":8}}}]}. '
    'Use only FEASIBLE incumbents. Check optimal flag. UNKNOWN needs more evidence.'
)


def _scalar(x):
    _check(abs(_number(x)) <= 1e12, 'magnitude over 1e12, rescale model')
    return x


def _bounds(rule):
    lo, hi = _interval(rule)
    return tuple(None if math.isinf(a) else _scalar(a) for a in (lo, hi))


def _vector(values, n):
    _check(isinstance(values, list) and len(values) == n, 'expected matching vector length')
    return [_scalar(v) for v in values]


def _coefficients(values, n):
    a = _vector(values, n)
    _check(all(v == 0 or abs(v) >= 1e-7 for v in a), 'tiny coefficient, rescale model')
    return a


def _measure(case, row, value, lo, hi):
    """Margin sign is determined before converting to JSON numbers."""
    margin = min(m for m in (value-lo if lo is not None else None,
                             hi-value if hi is not None else None) if m is not None)
    return dict(case=case, row=row, value=float(value), margin=float(margin),
                min=lo, max=hi, passed=margin >= 0)


def _summary(measures):
    return {'checks': len(measures),
            'binding_or_near': sorted(measures, key=lambda m: m['margin'])[:8],
            'cases_checked': sorted({m['case'] for m in measures})}


def _catalogue(spec):
    _check(set(spec) == {'limits', 'cases', 'candidates'}, 'expected limits, cases and candidates')
    cases, limits, candidates = spec['cases'], spec['limits'], spec['candidates']
    _check(isinstance(cases, list) and 1 <= len(cases) <= 64, 'expected 1-64 cases')
    labels = {_label(k) for k in cases}
    _check(len(labels) == len(cases), 'duplicate cases')
    _check(isinstance(limits, dict) and 1 <= len(limits) <= 128, 'expected 1-128 limits')
    intervals = {_label(k): _bounds(v) for k, v in limits.items()}
    _check(isinstance(candidates, list) and 1 <= len(candidates) <= 10000 and
           len(candidates)*len(cases)*len(limits) <= 100000, 'catalogue budget exceeded or empty')
    seen, diagnostics = set(), []
    unknown = feasible = 0
    winner = None
    for option in candidates:
        _check(isinstance(option, dict) and set(option) == {'id', 'cost', 'results'},
               'expected id, cost, results')
        key, cost, data = _label(option['id']), _scalar(option['cost']), option['results']
        _check(key not in seen, 'duplicate candidate')
        seen.add(key)
        _check(isinstance(data, dict) and data.keys() <= labels, 'unknown case')
        checks, missing = [], None
        for case in cases:
            values = data.get(case, {})
            _check(isinstance(values, dict) and values.keys() <= intervals.keys(), 'unknown metric')
            for metric, (lo, hi) in intervals.items():
                if values.get(metric) is None:
                    missing = missing or dict(case=case, row=metric, reason='missing')
                else:
                    checks.append(_measure(case, metric, _scalar(values[metric]), lo, hi))
        violation = next((x for x in checks if not x['passed']), None)
        if violation or missing:
            unknown += int(violation is None)
            if len(diagnostics) < 8:
                diagnostics.append(dict(candidate=key, **(violation or missing)))
            continue
        feasible += 1
        if winner is None or (cost, key) < winner[:2]:
            winner = cost, key, _summary(checks)
    result = dict(feasible=feasible, unknown=unknown, total=len(seen), diagnostics=diagnostics)
    if winner is None:
        return dict(result, status='UNKNOWN' if unknown else 'INFEASIBLE', optimal=False)
    cost, key, certificate = winner
    return dict(result, status='FEASIBLE', optimal=not unknown,
                incumbent=key, cost=cost, certificate=certificate)


def _parse(spec, nonlinear=False):
    extra = {'mode', 'terms'} if nonlinear else set()
    _check(set(spec) <= {'c', 'bounds', 'constraints', 'integrality', 'scenarios', 'incumbent'} | extra,
           'unexpected MILP field')
    c = spec.get('c')
    _check(isinstance(c, list) and 1 <= len(c) <= 128, 'expected 1-128 cost coefficients')
    n = len(c)
    c = _coefficients(c, n)
    integer = _vector(spec.get('integrality', [0]*n), n)
    _check(all(k in (0, 1) for k in integer), 'expected integrality 0 or 1')
    bounds = spec.get('bounds')
    _check(isinstance(bounds, list) and len(bounds) == n, 'expected finite bounds')
    for pair in bounds:
        a, b = _vector(pair, 2)
        _check(a <= b, 'inverted variable bounds')
    scenarios = spec.get('scenarios', {})
    _check(isinstance(scenarios, dict) and len(scenarios) <= 63 and 'base' not in scenarios,
           'expected at most 63 scenarios, base is reserved')
    rows = []
    for case, group in [('base', spec.get('constraints', [])), *scenarios.items()]:
        _label(case)
        _check(isinstance(group, list) and (case == 'base' or group)
               and len(rows)+len(group) <= 512, 'expected nonempty scenarios, at most 512 rows total')
        for num, row in enumerate(group):
            _check(isinstance(row, dict), 'expected row object')
            coeff = _coefficients(row.get('a'), n)
            lo, hi = _bounds({k: v for k, v in row.items() if k != 'a' and not (nonlinear and k == 'terms')})
            rows.append((case, num, coeff, lo, hi))
    _check(rows, 'expected at least one engineering constraint')
    seed = _vector(spec['incumbent'], n) if 'incumbent' in spec else None
    return c, integer, bounds, rows, seed


def _q(x):
    return Fraction(str(x))


def _evaluate(x, c, integer, bounds, rows, monomials=()):
    if len(x) != len(bounds) or not all(math.isfinite(v) for v in x):
        return None, [{'reason': 'invalid witness'}]
    design = []
    for k, (v, flag, (lo, hi)) in enumerate(zip(x, integer, bounds)):
        if flag:
            if abs(v-round(v)) > 1e-7:
                return None, [{'variable': k, 'reason': 'not integral'}]
            v = int(round(v))
        if not lo <= v <= hi:
            return None, [{'variable': k, 'reason': 'out of bounds'}]
        design.append(v)
    rational = [_q(v) for v in design]
    rational.extend(math.prod(rational[i] for i in indices) for indices in monomials)

    def dot(coeff):
        return sum((_q(a)*v for a, v in zip(coeff, rational) if a), Fraction())

    checks = [_measure(case, num, dot(coeff),
                       None if lo is None else _q(lo), None if hi is None else _q(hi))
              for case, num, coeff, lo, hi in rows]
    failed = [m for m in checks if not m['passed']]
    for m in checks:
        for field in ('min', 'max'):
            if m[field] is not None:
                m[field] = float(m[field])
    if failed:
        return None, failed[:6]
    return (dot(c), design, _summary(checks)), []


def _linear(spec):
    c, integer, bounds, rows, seed = _parse(spec)
    from scipy.optimize import Bounds, LinearConstraint, milp

    n = len(c)
    lower, upper = zip(*bounds)
    mat = [r[2] for r in rows]
    lows = [-math.inf if r[3] is None else r[3] for r in rows]
    highs = [math.inf if r[4] is None else r[4] for r in rows]
    diagnostics = []
    phases = []
    best = None

    def check(x, source):
        nonlocal best
        witness, errors = _evaluate(x, c, integer, bounds, rows)
        if errors:
            diagnostics.append(dict(phase=source, rejected=errors))
            return None
        if best is None or witness[0] < best[0]:
            best = witness
        return witness[0]

    def finish(optimal=False, impossible=False):
        result = dict(diagnostics=diagnostics, phases=phases, optimal=optimal)
        if best is None:
            return dict(result, status='INFEASIBLE' if impossible else 'UNKNOWN')
        return dict(result, status='FEASIBLE', cost=float(best[0]),
                    incumbent=best[1], certificate=best[2])

    def solve(phase, objective, seconds, relax=False):
        try:
            return run_solver(phase, objective, seconds, relax)
        except (RuntimeError, ValueError, FloatingPointError) as error:
            diagnostics.append(dict(phase=phase, reason=type(error).__name__))
            return None

    def run_solver(phase, objective, seconds, relax):
        # One artificial variable bounds the relative violation across both
        # sides of every row. Its witness is diagnostic only.
        if relax:
            matrix, limits = [], []
            for a, lo, hi in zip(mat, lows, highs):
                if math.isfinite(lo):
                    matrix.append([-v for v in a] + [-max(1., abs(lo))])
                    limits.append(-lo)
                if math.isfinite(hi):
                    matrix.append(a + [-max(1., abs(hi))])
                    limits.append(hi)
            boxes = Bounds([*lower, 0.], [*upper, math.inf])
            constraints = LinearConstraint(matrix, -math.inf, limits)
        else:
            boxes = Bounds(lower, upper)
            constraints = LinearConstraint(mat, lows, highs)
        result = milp(objective, bounds=boxes, constraints=constraints,
                      integrality=integer+[0] if relax else integer,
                      options={'time_limit': seconds, 'node_limit': 10000, 'mip_rel_gap': 0.})
        phases.append({'phase': phase, 'solver_status': int(result.status)})
        return result

    if seed is not None:
        check(seed, 'incumbent')
    if best is None:
        trial = solve('feasibility', [0]*n, 2.)
        if trial is None:
            return finish()
        if trial.status in (0, 1) and trial.x is not None:
            check(list(map(float, trial.x)), 'feasibility')
        if best is None:
            diagnostics.append({'reason': 'solver reported infeasible' if trial.status == 2
                                else 'no independently verified feasible witness'})
            if trial.status == 2:
                relaxed = solve('diagnose', [0]*n+[1], 1., relax=True)
                if relaxed is not None and relaxed.x is not None:
                    _, failed = _evaluate(list(map(float, relaxed.x[:n])), c, integer, bounds, rows)
                    diagnostics.append({'relaxed_witness_violations': failed})
            return finish(impossible=trial.status == 2)
    improved = solve('minimize', c, 3.)
    if improved is not None and improved.status in (0, 1) and improved.x is not None:
        witness_cost = check(list(map(float, improved.x)), 'minimize')
        if witness_cost is not None and witness_cost == best[0]:
            return finish(optimal=improved.status == 0)
    diagnostics.append({'reason': 'retained independently verified incumbent'})
    return finish()


def _polynomial(spec):
    """Continuous local search with bounded work. No global claims."""
    from time import monotonic

    import numpy as np
    from scipy.optimize import minimize

    c, integer, bounds, rows, seed = _parse(spec, nonlinear=True)
    n = len(c)
    _check(n <= 16 and not any(integer) and len(rows) <= 64,
           'continuous polynomial models require <=16 variables and <=64 rows')
    _check(all(abs(v) <= 1e6 for pair in bounds for v in pair), 'rescale polynomial variable')
    powers = []
    sources = [spec, *spec.get('constraints', [])]
    for group in spec.get('scenarios', {}).values():
        sources.extend(group)
    # Keep a column per term. Combining duplicate terms in machine precision
    # could lose information before exact rational re-evaluation.
    vectors = [c] + [r[2] for r in rows]
    for source, vector in zip(sources, vectors):
        terms = source.get('terms', [])
        _check(isinstance(terms, list) and len(terms)+len(powers) <= 128,
               'expected at most 128 polynomial terms')
        vector.extend([0]*(n+len(powers)-len(vector)))
        for term in terms:
            _check(isinstance(term, list) and 3 <= len(term) <= 5 and
                   all(type(i) is int and 0 <= i < n for i in term[1:]),
                   'expected [coefficient, variable indices...] of degree 2-4')
            vector.append(_scalar(term[0]))
            powers.append(term[1:])
    for vector in vectors:
        vector.extend([0]*(n+len(powers)-len(vector)))
    matrix = np.asarray(vectors, dtype=float)
    lower, upper = np.array(bounds, dtype=float).T
    # Each two-sided constraint becomes two residuals, both >= 0.
    tests = [(i, sign, limit) for i, row in enumerate(rows, 1)
             for sign, limit in zip((1, -1), row[3:]) if limit is not None]
    best = None
    diagnostics = []
    starts = [lower + f*(upper-lower) for f in (0.5, 0.25, 0.75, 0., 1.)]
    # Diagonal starts alone cannot find off-axis regions in symmetric models.
    if n > 1:
        odd = np.arange(n) % 2
        starts.extend([np.where(odd, lower, upper), np.where(odd, upper, lower)])
        starts.extend(np.random.default_rng(15).uniform(lower, upper, (3, n)))
    if seed is not None:
        starts.insert(0, np.array(seed, dtype=float))
    deadline = monotonic() + 3
    calls = 0

    def check(values):
        nonlocal best
        witness, errors = _evaluate(list(map(float, values)), c, integer, bounds, rows, powers)
        if errors:
            if len(diagnostics) < 4:
                diagnostics.append({'rejected': errors[:2]})
            return False
        if best is None or witness[0] < best[0]:
            best = witness
        return True

    def compute(x):
        nonlocal calls
        if monotonic() >= deadline or calls >= 6000:
            raise TimeoutError
        calls += 1
        data = [*x, *(math.prod(x[j] for j in indices) for indices in powers)]
        return matrix @ data

    def residuals(x):
        values = compute(x)
        return np.array([sign*(values[i]-limit)/max(1., abs(limit))
                         for i, sign, limit in tests])

    def penalty(x):
        violations = np.minimum(0., residuals(x))
        return violations @ violations

    for start in starts:
        try:
            x = start
            if not check(x):
                restored = minimize(penalty, np.clip(x, lower, upper), method='SLSQP',
                                    bounds=bounds, options={'maxiter': 60, 'ftol': 1e-14})
                x = np.asarray(restored.x)
                if not check(x):
                    continue
            proposal = minimize(lambda v: compute(v)[0], x, method='SLSQP', bounds=bounds,
                                constraints={'type': 'ineq', 'fun': residuals},
                                options={'maxiter': 80, 'ftol': 1e-11})
            y = np.asarray(proposal.x)
            if not check(y) and y.shape == x.shape and np.all(np.isfinite(y)):
                # Retry just inside the constraint rather than admitting a
                # numerical tolerance on declared engineering requirements.
                for alpha in (1e-9, 1e-6, 1e-3, 0.1, 0.5):
                    if check(y+alpha*(x-y)):
                        break
        except TimeoutError:
            diagnostics.append({'reason': 'polynomial search budget reached'})
            break
        except (RuntimeError, ValueError, FloatingPointError) as error:
            diagnostics.append({'reason': type(error).__name__})
            break
    result = dict(optimal=False, diagnostics=diagnostics, evaluations=calls,
                  method='continuous local search')
    if best is None:
        return dict(result, status='UNKNOWN')
    return dict(result, status='FEASIBLE', cost=float(best[0]), incumbent=best[1],
                certificate=best[2])


def optimize(spec: dict) -> dict:
    """Return feasible incumbents only. Optimality is solver-reported for MILP.

    The cost and each row must use caller-normalized, consistent units. Invalid
    requests raise ValueError. INFEASIBLE is relative to the submitted problem.
    """
    _check(isinstance(spec, dict), 'expected optimization object')
    if spec.get('mode') == 'polynomial':
        return _polynomial(spec)
    return _catalogue(spec) if 'candidates' in spec else _linear(spec)
