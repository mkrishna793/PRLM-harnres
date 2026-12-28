"""Expand compact assertions to Python tests, executed only by the cell kernel."""
import ast
import keyword
import math
import re


def _dynamic(expr):
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1:
        if isinstance(expr.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE)):
            if ast.dump(expr.left) == ast.dump(expr.comparators[0]):
                return False
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        if any(isinstance(v, ast.Constant) and v.value for v in expr.values):
            return False
    return any(isinstance(n, ast.Name) for n in ast.walk(expr))


def meaningful_tests(tests):
    """Heuristic for live assertions. This alone never proves engineering validity."""
    if type(tests) is not str or not tests.strip() or len(tests) > 200_000:
        return False
    try:
        pending = ast.parse(tests).body[:]
        definitions = {n.name: n for n in pending if isinstance(n, ast.FunctionDef)}
        while pending:
            node = pending.pop()
            if isinstance(node, ast.Assert) and _dynamic(node.test):
                return True
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                f = node.value.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', '')
                if isinstance(f, ast.Name) and name in definitions:
                    pending.extend(definitions.pop(name).body)
                if re.fullmatch(r'assert(?:_[a-z]\w*|[A-Z]\w*)', name):
                    if any(_dynamic(arg) for arg in node.value.args):
                        return True
            if isinstance(node, ast.If):
                if isinstance(node.test, ast.Constant):
                    pending.extend(node.body if node.test.value else node.orelse)
                    continue
                if _dynamic(node.test) and any(isinstance(s, ast.Raise) for s in node.body + node.orelse):
                    return True
            if isinstance(node, (ast.For, ast.If, ast.While, ast.With, ast.Try)):
                pending.extend(node.body)
                pending.extend(getattr(node, 'orelse', ()))
    except (SyntaxError, ValueError, RecursionError):
        return False
    return False


def _require(ok, message):
    if not ok:
        raise ValueError('checks: ' + message)


def _number(value):
    _require(type(value) in (int, float) and abs(value) <= 1.7976931348623157e308
             and math.isfinite(value), 'expected a finite number')
    return value


def _dimensions(value, budget, depth=0):
    budget[0] -= 1
    _require(budget[0] >= 0 and depth <= 8, 'close reference too large')
    if type(value) is list:
        _require(1 <= len(value) <= 512, 'invalid close list')
        sizes = {_dimensions(v, budget, depth+1) for v in value}
        _require(len(sizes) == 1, 'ragged close reference')
        return (len(value), *next(iter(sizes)))
    _number(value)
    return ()


def _numeric(rule):
    _require(not rule.keys()-{'var','shape','finite','min','max','unit','close','rtol','atol'},
             'unsupported numeric check')
    var = rule['var']
    _require(type(var) is str and re.fullmatch(r'[A-Za-z_]\w{0,95}', var, re.ASCII)
             and not keyword.iskeyword(var) and not var.startswith('__'), 'invalid variable name')
    _require(len(rule)>1 and rule.get('finite', True) is True, 'finite must be true')
    lines = ['import numpy as np']
    if 'unit' in rule:
        unit = rule['unit']
        _require(type(unit) is str and 0<len(unit)<=64 and unit.isprintable(), 'invalid unit')
        lines.append(f'v = v.to({unit!r}).magnitude')
    lines += ['a = np.asarray(v)', 'assert a.size > 0 and a.dtype.kind in "iufc", "numeric value required"',
              'assert np.isfinite(a).all(), "non-finite values"']
    if 'shape' in rule:
        shape = rule['shape']
        _require(type(shape) is list and len(shape)<=8 and all(type(n) is int and 0<n<=10**9 for n in shape),
                 'invalid shape')
        lines.append(f'assert a.shape == {tuple(shape)!r}, "shape mismatch"')
    for name, sign in [('min','>='),('max','<=')]:
        if name in rule:
            limit = _number(rule[name])
            lines.append(f'assert not np.iscomplexobj(a) and (a {sign} {limit!r}).all(), "{name} violated"')
    if 'min' in rule and 'max' in rule:
        _require(rule['min'] <= rule['max'], 'inverted bounds')
    if 'close' in rule:
        shape = _dimensions(rule['close'], [1024])
        rt, at = _number(rule.get('rtol',1e-6)), _number(rule.get('atol',1e-9))
        _require(rt>=0 and at>=0, 'negative tolerance')
        lines.append(f'assert a.shape == {shape!r}, "reference shape mismatch"')
        lines.append(f'assert np.allclose(a, {rule["close"]!r}, rtol={rt!r}, atol={at!r}), "not close"')
    else:
        _require(not rule.keys() & {'rtol','atol'}, 'tolerances require close')
    return var, lines


_FILE_TESTS = {
    'zip': """import zipfile
with zipfile.ZipFile(v) as z:
    items = z.infolist()
    assert len(items) == len(expected) and set(z.namelist()) == set(expected), "ZIP member mismatch"
    assert all(0 < i.file_size <= 32*1024**2 for i in items), "empty or oversized ZIP member"
    assert sum(i.file_size for i in items) <= 64*1024**2, "ZIP expansion limit"
    assert z.testzip() is None, "bad ZIP CRC" """,
    'csv': """import csv, io
with io.StringIO(v.read_text(encoding="utf-8-sig"), newline="") as f:
    rows = csv.reader(f, strict=True)
    hdr = next(rows, [])
    assert len(hdr) == len(set(hdr)) and set(expected) <= set(hdr), "CSV header mismatch"
    count = 0
    for row in rows:
        assert len(row) == len(hdr), "ragged CSV"
        count += 1
    assert count, "CSV has no rows" """,
    'json': """import json
obj = json.loads(v.read_text(encoding="utf-8-sig"))
assert isinstance(obj, dict) and set(expected) <= obj.keys(), "JSON key mismatch" """,
}


def _artifact(rule):
    index = rule.get('out')
    _require(type(index) is int and 0<=index<32, 'bad OUT index')
    options = rule.keys() & _FILE_TESTS.keys()
    _require(len(rule)==2 and len(options)==1, 'expected exactly one of zip/csv/json')
    kind, = options
    names = rule[kind]
    _require(type(names) is list and 1<=len(names)<=256 and
             all(type(n) is str and 0<len(n)<=256 and n.isprintable() for n in names)
             and len(set(names))==len(names), 'invalid expected names')
    if kind == 'zip':
        _require(all(not re.match(r'[a-zA-Z]:', n) and '\\' not in n and
                     not set(n.split('/')) & {'', '.', '..'} for n in names), 'unsafe ZIP name')
    limit = 32 if kind=='zip' else 8
    lines = [f'assert v.is_file() and not v.is_symlink() and 0 < v.stat().st_size <= {limit}*1024**2',
             f'expected = {names!r}', *_FILE_TESTS[kind].strip().splitlines()]
    return f'OUT[{index}]', lines


def prepare(job):
    """Compile checks from data, never interpolate arbitrary Python or file paths."""
    _require(type(job) is dict, 'invalid job')
    spec = job.get('spec')
    if job.get('op') != 'python' or type(spec) is not dict or 'checks' not in spec:
        return dict(job)
    spec = dict(spec)
    rules = spec.pop('checks')
    _require(type(rules) is list and 1<=len(rules)<=16, 'supply 1 to 16 rules')
    tests = spec.get('tests','')
    _require(type(tests) is str, 'tests must be text')
    parts = [tests]
    for i, rule in enumerate(rules):
        _require(type(rule) is dict and all(type(k) is str for k in rule), 'bad rule')
        arg, lines = _numeric(rule) if 'var' in rule else _artifact(rule)
        name = f'__smater_check_{i}'
        parts.extend([f'def {name}(v):', *('    '+line for line in lines), f'{name}({arg})'])
        _require(sum(len(p.encode())+1 for p in parts) <= 32000, 'generated tests exceed 32 KB')
    spec['tests'] = '\n'.join(parts)
    return dict(job, spec=spec)
