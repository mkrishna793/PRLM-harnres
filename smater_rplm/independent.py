"""Independent residual checks of supplied engineering claims, without solver state.

The caller owns the model assumptions, source bindings and design limits. A passing
calculation checks only the supplied operating point and listed scalar constraints.
"""
import json
import math
import re
from functools import lru_cache
from decimal import Decimal
from pint.errors import PintError

GUIDE = """verify(spec): exact keys, kind below. Quantities as strings '5 kN', '2 m',
'3 kN*m', '20 mm^4', '5 L/s', '1 cP'. Dimensionless inputs numeric. Claim tolerance
0.1%, limits strict. Supply named claims and limits as well as inputs.
dc_network: nodes [[id,voltage,external_injected_current]], branches
[[from_id,to_id,resistance,signed_current,max_power]] (DC resistors only).
pump_line: flow diameter length density viscosity roughness lift minor_k efficiency
head power max_power (dynamic viscosity Pa*s, static lift between open tanks, shaft W).
open_channel: bottom side slope manning_n flow height min_freeboard depth max_speed
(uniform trapezoid, side H/V, slope fraction, Manning n numeric in SI).
simple_beam: span points [[x,force]] udl modulus inertia left right peak_moment
deflection max_moment max_deflection max_shear (full-span UDL, downward loads,
left/right reaction forces, positive peak deflection, Euler-Bernoulli).
mesh_convergence: quantity (pressure/length/force/moment/power/voltage/current/flow),
spacing and values (three equally ratioed coarse-to-fine meshes), max_error (absolute)."""

_G = 9.80665
_UNIT = re.compile(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?)\s*'
                   r'([a-zA-ZΩµ]+(?:\^[234])?(?:[*/][a-zA-ZΩµ]+(?:\^[234])?){0,3})')


@lru_cache(maxsize=1)
def _registry():
    from pint import UnitRegistry
    return UnitRegistry()


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _number(x, key, positive=True, zero=False):
    _require(type(x) in (int, float) and math.isfinite(x), f'{key}: finite number required')
    if positive:
        _require(x >= 0 if zero else x > 0, f'{key}: invalid sign or zero')
    return float(x)


def _q(value, unit, key, *, zero=False, signed=False):
    match = _UNIT.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 80 else None
    _require(match, f'{key}: expected quantity convertible to {unit}')
    try:
        si = _registry().convert(float(match[1]), match[2], unit)
    except (PintError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        raise ValueError(f'{key}: incompatible unit, expected {unit}') from exc
    _require(si != 0 or not Decimal(match[1]), f'{key}: quantity underflow')
    return _number(si, key, not signed, zero)


def _rows(seq, n, name, empty=False):
    _require(isinstance(seq, list) and (empty or seq) and len(seq) <= 256 and
             all(isinstance(row, list) and len(row) == n for row in seq),
             f'{name}: expected up to 256 rows of width {n}')
    return seq


class _Audit:
    def __init__(self, spec):
        self.spec = spec
        self.used = {'kind'}
        self.checks = []
        self.evidence = {}

    def get(self, key):
        self.used.add(key)
        return self.spec[key]

    def q(self, key, unit, **opts):
        return _q(self.get(key), unit, key, **opts)

    def check(self, name, value, expected, unit, *, limit=False, scale=None):
        residual = value - expected
        tol = 0 if limit else 0.001 * (abs(expected) if scale is None else abs(scale))
        _require(all(math.isfinite(z) for z in (value, expected, residual, tol)),
                 f'{name}: non-finite result')
        ok = residual <= 0 if limit else abs(residual) <= tol
        self.checks.append(dict(name=name, value=value, expected=expected, unit=unit,
                                relation='<=' if limit else '~=', tolerance=tol,
                                residual=residual, status='PASS' if ok else 'FAIL'))

    def claim(self, key, actual, unit, **opts):
        self.check(key, self.q(key, unit, **opts), actual, unit)

    def limit(self, key, actual, unit):
        self.check(key, actual, self.q(key, unit), unit, limit=True)


def _dc(a):
    volts, injections, currents = {}, {}, {}
    for i, (node, v, j) in enumerate(_rows(a.get('nodes'), 3, 'nodes')):
        _require(isinstance(node, str) and 0 < len(node) <= 64 and node.strip() == node
                 and node not in volts, f'nodes[{i}]: duplicate or invalid id')
        volts[node] = _q(v, 'V', f'voltage[{i}]', signed=True)
        injections[node] = _q(j, 'A', f'injection[{i}]', signed=True)
        currents[node] = []
    adjacent = {n:set() for n in volts}
    powers = []
    for i, (u, v, r, current, cap) in enumerate(_rows(a.get('branches'), 5, 'branches')):
        _require(u in volts and v in volts and u != v, f'branches[{i}]: invalid nodes')
        adjacent[u].add(v)
        adjacent[v].add(u)
        r = _q(r, 'ohm', f'resistance[{i}]')
        current = _q(current, 'A', f'current[{i}]', signed=True)
        currents[u].append(current)
        currents[v].append(-current)
        a.check(f'ohm[{i}]', current*r, volts[u]-volts[v], 'V')
        power = current**2*r
        powers.append(power)
        a.check(f'power[{i}]', power, _q(cap,'W',f'cap[{i}]'), 'W', limit=True)
    root = next(iter(volts))
    seen, todo = {root}, [root]
    while todo:
        new = adjacent[todo.pop()] - seen
        seen.update(new)
        todo.extend(new)
    _require(len(seen) == len(volts), 'disconnected network')
    for n, flows in currents.items():
        a.check('KCL:'+n, math.fsum(flows), injections[n], 'A',
                scale=max(map(abs, flows)))
    a.check('net_injection', math.fsum(injections.values()), 0, 'A',
            scale=max(map(abs, injections.values())))
    supplied = math.fsum((volts[n]-volts[root])*j for n, j in injections.items())
    a.check('energy', supplied, math.fsum(powers), 'W')
    a.evidence.update(dissipation_W=math.fsum(powers), net_injected_W=supplied)


def _root(f, lo, hi):
    """Bracketed increasing residual on a finite interval."""
    _require(f(lo) <= 0 <= f(hi), 'no root in physical range')
    for _ in range(90):
        mid = lo+(hi-lo)/2
        y = f(mid)
        _require(math.isfinite(y), 'invalid numerical residual')
        if y == 0:
            return mid
        if y < 0:
            lo = mid
        else:
            hi = mid
    return lo+(hi-lo)/2


def _pump(a):
    # Uniform circular pipe, incompressible Newtonian fluid, no reservoir velocity head.
    q, d, length = a.q('flow','m^3/s'), a.q('diameter','m'), a.q('length','m')
    rho, mu = a.q('density','kg/m^3'), a.q('viscosity','Pa*s')
    rr = a.q('roughness','m',zero=True)/d
    k = _number(a.get('minor_k'),'minor_k',zero=True)
    eta = _number(a.get('efficiency'),'efficiency')
    _require(eta <= 1 and rr <= .05, 'invalid efficiency or relative roughness')
    v = 4*q/(math.pi*d*d)
    re_d = rho*v*d/mu
    if 0 < re_d < 2300:
        f = 64/re_d
    elif 4000 <= re_d <= 1e8:
        x = _root(lambda x: x + 2*math.log10(rr/3.7 + 2.51*x/re_d), 1., 30.)
        f = 1/x**2
    else:
        raise ValueError('Reynolds number in transition or outside supported range')
    loss = (f*length/d+k)*v*v/(2*_G)
    head = a.q('lift','m',signed=True) + loss
    _require(head > 0, 'positive pump head required')
    shaft = rho*q*_G*head/eta
    a.claim('head',head,'m')
    a.claim('power',shaft,'W')
    a.limit('max_power',max(shaft,a.q('power','W')),'W')
    a.evidence.update(reynolds=re_d, darcy_f=f, loss_m=loss, velocity_m_s=v)


def _channel(a):
    b, height = a.q('bottom','m'), a.q('height','m')
    z = _number(a.get('side'),'side',zero=True)
    slope = _number(a.get('slope'),'slope')
    n = _number(a.get('manning_n'),'manning_n')
    q = a.q('flow','m^3/s')
    free = a.q('min_freeboard','m',zero=True)
    _require(free < height and slope <= 1, 'invalid freeboard or slope')
    def area(y):
        return (b+z*y)*y
    def capacity(y):
        radius = area(y)/(b+2*y*math.hypot(1,z))
        return area(y)*radius**(2/3)*math.sqrt(slope)/n
    a.check('capacity', q, capacity(height-free),'m^3/s',limit=True)
    depth = _root(lambda y: capacity(y)-q, 0., height)
    a.claim('depth', depth,'m')
    a.check('flow_balance',capacity(depth),q,'m^3/s')
    claimed = a.q('depth','m')
    a.check('water_level',max(depth,claimed),height-free,'m',limit=True)
    speed = q/area(depth)
    a.limit('max_speed',max(speed,q/area(claimed)),'m/s')
    a.evidence.update(freeboard_m=height-depth, velocity_m_s=speed,
                      froude=speed/math.sqrt(_G*area(depth)/(b+2*z*depth)))


def _beam(a):
    # Positive downward transverse loads guarantee a monotone integrated curvature.
    span = a.q('span','m')
    w = a.q('udl','N/m',zero=True)
    ei = a.q('modulus','Pa')*a.q('inertia','m^4')
    loads = [(_q(x,'m','position'),_q(f,'N','point load'))
             for x,f in _rows(a.get('points'),2,'points',empty=True)]
    _require((w or loads) and all(x < span for x,_ in loads), 'check load positions and magnitudes')
    left = w*span/2 + math.fsum(p*(span-x)/span for x,p in loads)
    right = w*span/2 + math.fsum(p*x/span for x,p in loads)
    a.claim('left',left,'N')
    a.claim('right',right,'N')
    a.check('force_balance',a.q('left','N')+a.q('right','N'),w*span+math.fsum(p for _,p in loads),'N')
    def shear(x):
        return left-w*x-math.fsum(p for u,p in loads if u <= x)
    def integral(x, j):
        return (left*x**j-math.fsum(p*max(0,x-u)**j for u,p in loads)
                -w*x**(j+1)/(j+1))/math.factorial(j)
    xm = _root(lambda x: -shear(x), 0., span)
    moment = integral(xm,1)
    c = integral(span,3)/span
    xd = _root(lambda x: integral(x,2)-c, 0., span)
    displacement = (c*xd-integral(xd,3))/ei
    a.claim('peak_moment',moment,'N*m')
    a.claim('deflection',displacement,'m')
    a.limit('max_shear',max(left,right,a.q('left','N'),a.q('right','N')),'N')
    a.limit('max_moment',max(moment,a.q('peak_moment','N*m')),'N*m')
    a.limit('max_deflection',max(displacement,a.q('deflection','m')),'m')
    a.evidence.update(moment_x_m=xm, deflection_x_m=xd, flexural_rigidity_Nm2=ei)


def _mesh(a):
    """Three-grid Richardson extrapolation with a 1.25 fine-grid safety factor."""
    units = dict(pressure='Pa',length='m',force='N',moment='N*m',
                 power='W',voltage='V',current='A',flow='m^3/s')
    unit = units[a.get('quantity')]
    spacing, values = a.get('spacing'), a.get('values')
    _require(all(isinstance(v,list) and len(v)==3 for v in (spacing, values)),
             'three grid spacings and observations required')
    h0,h1,h2 = [_q(v,'m','spacing') for v in spacing]
    ratio = h1/h2
    _require(1.3 <= ratio <= 10 and math.isclose(h0/h1,ratio,rel_tol=1e-6),
             'require uniform refinement ratio in [1.3,10]')
    coarse,medium,fine = [_q(v,unit,'values',signed=True) for v in values]
    d0,d1 = coarse-medium,medium-fine
    _require(abs(d1)>32*math.ulp(max(map(abs,(coarse,medium,fine)))) and d0/d1>1,
             'differences must be resolved, monotone and contracting')
    order = math.log(d0/d1)/math.log(ratio)
    _require(.25 <= order <= 8, 'observed order outside supported range')
    error = d1/(d0/d1-1)
    estimate = 1.25*abs(error)
    a.evidence.update(order=order, unit=unit, extrapolated=fine-error,
                      error_estimate=estimate, refinement_ratio=ratio)
    a.limit('max_error',estimate,unit)


_MODELS = {'dc_network':_dc, 'pump_line':_pump, 'open_channel':_channel,
           'simple_beam':_beam, 'mesh_convergence':_mesh}


def verify(spec: dict) -> dict:
    """Check one claimed solution. Invalid or unsupported models always fail."""
    a = _Audit(spec)
    try:
        _require(isinstance(spec,dict) and isinstance(spec.get('kind'),str)
                 and spec['kind'] in _MODELS, 'unsupported model')
        _MODELS[spec['kind']](a)
        _require(set(spec)==a.used, 'unexpected fields, check model schema')
        diagnostics = [c['name'] for c in a.checks if c['status']=='FAIL']
        result = dict(status='FAIL' if diagnostics else 'PASS', checks=a.checks,
                      evidence=a.evidence, diagnostics=diagnostics, kind=spec['kind'],
                      scope='Supplied operating point and stated limits only')
        json.dumps(result, allow_nan=False)
        return result
    except (ValueError, TypeError, ArithmeticError, KeyError) as exc:
        return dict(status='FAIL', diagnostics=[str(exc)[:180]], checks=a.checks, evidence={})
