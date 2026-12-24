import json
import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from smater_rplm.feasible import optimize


class PolynomialDesign(unittest.TestCase):
    def setUp(self):
        self.problem = dict(mode='polynomial', c=[1, 1], bounds=[[0, 5], [0, 5]],
                            constraints=[dict(a=[0, 0], terms=[[1, 0, 1]], min=1)],
                            scenarios={'hot': [dict(a=[0, 0], terms=[[1, 0, 1]], min=4)]})

    def test_product_requirement(self):
        r = optimize(self.problem)
        self.assertEqual(r['status'], 'FEASIBLE')
        self.assertAlmostEqual(r['cost'], 4., places=4)
        self.assertFalse(r['optimal'])
        self.assertEqual(r['certificate']['checks'], 2)
        self.assertIn('hot', r['certificate']['cases_checked'])
        json.dumps(r, allow_nan=False)

    def test_nonconvex_objective(self):
        p = dict(mode='polynomial', c=[0], terms=[[1, 0, 0, 0, 0], [-2, 0, 0]],
                 bounds=[[-2, 2]], constraints=[dict(a=[1], min=0)])
        r = optimize(p)
        self.assertAlmostEqual(r['cost'], -1., places=5)
        self.assertAlmostEqual(r['incumbent'][0], 1., places=4)

    def test_unknown_for_no_witness(self):
        self.problem['scenarios']['hot'][0]['min'] = 26
        r = optimize(self.problem)
        self.assertEqual(r['status'], 'UNKNOWN')
        self.assertNotIn('incumbent', r)
        self.assertTrue(r['diagnostics'])

    def test_off_diagonal_feasible_set(self):
        p = dict(mode='polynomial', c=[0, 0], bounds=[[-1, 1], [-1, 1]],
                 constraints=[dict(a=[0, 0], terms=[[1, 0, 1]], max=-0.9)])
        r = optimize(p)
        self.assertEqual(r['status'], 'FEASIBLE')
        self.assertLessEqual(r['evaluations'], 6000)

    def test_untrusted_solver_and_incumbent(self):
        p = dict(self.problem, incumbent=[2, 2])
        with patch('scipy.optimize.minimize', return_value=SimpleNamespace(x=[1., 1.], success=True)):
            r = optimize(p)
            self.assertEqual(r['incumbent'], [2, 2])
        with patch('scipy.optimize.minimize', side_effect=RuntimeError('solver error')):
            self.assertEqual(optimize(p)['cost'], 4)

    def test_closed_grammar(self):
        for changes in (dict(terms=[[1, 0, 2]]), dict(terms='x*x'), dict(terms=[[1, 0, True]]),
                        dict(integrality=[0, 1]), dict(terms=[[1, 0, 0, 0, 0, 0]]),
                        dict(mode='python'), dict(terms=[[1, 0, 0]] * 300)):
            with self.assertRaises(ValueError):
                optimize(dict(self.problem, **changes))


class RobustDesign(unittest.TestCase):
    def setUp(self):
        self.problem = dict(c=[3, 2], integrality=[1, 1], bounds=[[0, 4], [0, 5]],
                            constraints=[dict(a=[2, 1], min=7)],
                            scenarios={"peak": [dict(a=[1, 2], min=8)]})

    def test_coupled_cases_and_certificate(self):
        r = optimize(self.problem)
        self.assertEqual((r['status'], r['cost'], r['incumbent']), ('FEASIBLE', 12, [2, 3]))
        self.assertTrue(r['optimal'])
        self.assertEqual(r['certificate']['checks'], 2)
        self.assertIn("peak", json.dumps(r, allow_nan=False))
        self.assertEqual(optimize(self.problem)['cost'], r['cost'])

    def test_mixed_negative_and_equalities(self):
        r = optimize(dict(c=[1, -1], bounds=[[0, 4], [-2, 5]], integrality=[1, 0],
                          constraints=[dict(a=[2, 1], min=6.5, max=6.5)]))
        self.assertEqual(r['incumbent'], [1, 4.5])

    def test_compare_exhaustive(self):
        rng = random.Random(513)
        for i in range(12):
            a, b = rng.randrange(15), rng.randrange(16)
            self.problem['constraints'][0]['min'] = a
            self.problem['scenarios']['peak'][0]['min'] = b
            r = optimize(self.problem)
            costs = [3*x+2*y for x in range(5) for y in range(6)
                     if 2*x+y >= a and x+2*y >= b]
            if costs:
                self.assertEqual(r['cost'], min(costs))
            else:
                self.assertEqual(r['status'], 'INFEASIBLE')

    def test_conflict_has_diagnostics_without_delivering(self):
        self.problem['scenarios']['peak'].append(dict(a=[2, 1], max=5))
        r = optimize(self.problem)
        self.assertEqual(r['status'], 'INFEASIBLE')
        self.assertNotIn('incumbent', r)
        self.assertTrue(r['diagnostics'])
        json.dumps(r, allow_nan=False)

    def test_timeout_keeps_valid_design(self):
        stop = SimpleNamespace(status=1, x=None)
        with patch("scipy.optimize.milp", return_value=stop):
            r = optimize(dict(self.problem, incumbent=[4, 5]))
            self.assertEqual(r['incumbent'], [4, 5])
            self.assertFalse(r['optimal'])
            self.assertEqual(optimize(dict(self.problem, incumbent=[0, 0]))['status'], 'UNKNOWN')

    def test_incumbent_survives_solver_error_or_poorer_claimed_optimum(self):
        p = dict(self.problem, incumbent=[2, 3])
        with patch('scipy.optimize.milp', side_effect=RuntimeError('solver failed')):
            self.assertEqual(optimize(p)['incumbent'], [2, 3])
        with patch('scipy.optimize.milp', return_value=SimpleNamespace(status=0, x=[4, 5])):
            r = optimize(p)
            self.assertEqual(r['cost'], 12)
            self.assertFalse(r['optimal'])

    def test_solver_does_not_drop_small_coefficients(self):
        with self.assertRaisesRegex(ValueError, 'rescale'):
            optimize(dict(self.problem, c=[1e-19, 3]))

    def test_reject_solver_invalid_then_keep_seed(self):
        for bad in ([0, 0], [2.1, 3], [5, 4], [float('nan'), 1]):
            with patch("scipy.optimize.milp", return_value=SimpleNamespace(status=0, x=bad)):
                r = optimize(dict(self.problem, incumbent=[4, 5]))
                self.assertEqual(r['incumbent'], [4, 5])
                self.assertFalse(r['optimal'])
                self.assertTrue(r['diagnostics'])
                json.dumps(r, allow_nan=False)

    def test_decimal_boundary_and_small_violation(self):
        p = dict(c=[1, 1], bounds=[[1, 1], [1, 1]],
                 constraints=[dict(a=[0.1, 0.2], max=0.3)])
        self.assertEqual(optimize(p)['status'], 'FEASIBLE')
        p['constraints'][0]['max'] = 0.299999999999
        self.assertNotEqual(optimize(p)['status'], 'FEASIBLE')

    def test_limits_and_schema(self):
        for change in (dict(bounds=[[1, None], [0, 2]]), dict(integrality=[0, 2]),
                       dict(c=[True, 3]), dict(c=[1]*257), dict(constraints=[],
                       scenarios={}), dict(deadline=5), dict(incumbent=[1]),
                       dict(scenarios={'peak': []}), dict(c=[float('inf'), 2]),
                       dict(constraints=[dict(a=[2, 1], min=2, unit='bad')])):
            with self.assertRaises(ValueError):
                optimize(dict(self.problem, **change))

    def test_catalogue_never_accepts_missing_cases(self):
        p = dict(limits={'pressure': {'max': 5}}, cases=['cold', 'hot'], candidates=[
            dict(id='thin', cost=1, results={'cold': {'pressure': 3}, 'hot': {'pressure': 7}}),
            dict(id='mid', cost=2, results={'cold': {'pressure': 3}}),
            dict(id='thick', cost=3, results={'cold': {'pressure': 2}, 'hot': {'pressure': 4}})])
        r = optimize(p)
        self.assertEqual((r['incumbent'], r['cost'], r['optimal']), ('thick', 3, False))
        self.assertEqual(r['certificate']['checks'], 2)
        self.assertEqual(r['unknown'], 1)
        p['candidates'].pop()
        self.assertEqual(optimize(p)['status'], 'UNKNOWN')
        p['candidates'].pop()
        self.assertEqual(optimize(p)['status'], 'INFEASIBLE')

    def test_catalogue_ties_and_rejection(self):
        c = dict(id='b', cost=3, results={'S': {'stress': 11}})
        p = dict(limits={'stress': {'min': 10}}, cases=['S'], candidates=[c, dict(c, id='a')])
        r = optimize(p)
        self.assertTrue(r['optimal'])
        self.assertEqual(r['incumbent'], 'a')
        for change in (dict(cases=['S', 'S']), dict(candidates=[c, c]), dict(limits={}),
                       dict(candidates=[dict(c, results={'new': {}})])):
            with self.assertRaises(ValueError):
                optimize(dict(p, **change))
