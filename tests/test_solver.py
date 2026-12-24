import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from smater_rplm.solver import analyze_graph, optimize, render_graph


class Catalog(unittest.TestCase):
    def setUp(self):
        self.spec = {"candidates": [{"id": "A", "cost": 8, "kw": 10},
                                    {"id": "B", "cost": 10, "kw": 8.89}],
                     "limits": {"kw": {"max": 9.5}}}

    def test_cheapest_feasible_only(self):
        choice = optimize(self.spec)
        self.assertEqual((choice["status"], choice["selected"], choice["cost"]),
                         ("OPTIMAL", "B", 10))
        self.spec["limits"]["kw"]["min"] = 9
        self.assertEqual(optimize(self.spec)["status"], "INFEASIBLE")

    def test_missing_data_blocks_optimality(self):
        del self.spec["candidates"][0]["kw"]
        self.assertEqual(optimize(self.spec)["status"], "FEASIBLE")
        self.spec["limits"]["kw"]["max"] = 1
        self.assertEqual(optimize(self.spec)["status"], "UNKNOWN")

    def test_reject_nonfinite_and_typos(self):
        for bad in (math.inf, math.nan, True, "8"):
            self.spec["candidates"][0]["cost"] = bad
            with self.assertRaises(ValueError):
                optimize(self.spec)
        self.spec["candidates"][0]["cost"] = 8
        self.spec["limits"]["kw"] = {"mx": 8}
        with self.assertRaises(ValueError):
            optimize(self.spec)


class Linear(unittest.TestCase):
    def setUp(self):
        self.spec = {"c": [1, 2], "constraints": [{"a": [1, 1], "min": 2.5}],
                     "bounds": [[0, 5], [0, 4]], "integrality": [1, 0]}

    def test_mixed_integer_and_continuous(self):
        result = optimize(self.spec)
        self.assertEqual(result["status"], "OPTIMAL")
        self.assertAlmostEqual(result["cost"], 3.0)
        self.assertEqual(result["x"][0], round(result["x"][0]))
        del self.spec["integrality"]
        self.assertAlmostEqual(optimize(self.spec)["cost"], 2.5)

    def test_unbounded(self):
        self.assertEqual(optimize({"c": [-1]})["status"], "UNBOUNDED")

    def test_infeasible_and_nonfinite_objective(self):
        self.spec["constraints"][0]["min"] = 12
        self.assertEqual(optimize(self.spec)["status"], "INFEASIBLE")
        self.spec["c"][0] = math.nan
        with self.assertRaises(ValueError):
            optimize(self.spec)

    def test_independent_check_on_solver_witness(self):
        for witness in [[1, 0], [1.5, 2], [8, 2], [math.inf, 3]]:
            result = SimpleNamespace(status=0, x=witness, fun=1)
            with patch("scipy.optimize.milp", return_value=result):
                ans = optimize(self.spec)
                self.assertEqual(ans["status"], "UNKNOWN")
                json.dumps(ans, allow_nan=False)


class Network(unittest.TestCase):
    def setUp(self):
        self.network = {"nodes": ["A", "B", "C"], "unit": "kg/s",
                        "edges": [{"source": "A", "target": "B", "flow": 5},
                                  {"source": "B", "target": "C", "flow": 5}],
                        "injections": {"A": 5, "C": -5}}

    def test_dependencies_and_residuals(self):
        result = analyze_graph(self.network | {"focus": "B"})
        self.assertEqual(result["order"], ["A", "B", "C"])
        self.assertEqual(result["upstream"], ["A"])
        self.assertEqual(result["downstream"], ["C"])
        self.assertEqual(result["conservation"], "PASS")
        self.network["edges"][0]["flow"] = 7
        out = analyze_graph(self.network)
        self.assertEqual(out["conservation"], "FAIL")
        self.assertEqual(out["balances"]["B"], 2)

    def test_cycles_parallel_unknowns(self):
        self.network["edges"].extend([{"source": "C", "target": "B", "flow": 3},
                                      {"source": "B", "target": "C", "flow": 3}])
        result = analyze_graph(self.network)
        self.assertEqual(result["conservation"], "PASS")
        self.assertEqual(result["cycles"], [["B", "C"]])
        self.assertIsNone(result["order"])
        del self.network["edges"][0]["flow"]
        self.assertEqual(analyze_graph(self.network)["conservation"], "UNKNOWN")

    def test_missing_endpoints_and_units(self):
        for changes in ({"target": "D"}, {"unit": "g/s"}, {"flow": math.nan}):
            graph = self.network | {"edges": [self.network["edges"][0] | changes]}
            with self.assertRaises(ValueError):
                analyze_graph(graph)

    def test_png(self):
        self.assertTrue(render_graph(self.network).startswith(bytes.fromhex("89504e470d0a1a0a")))

    def test_self_dependency_and_graph_only(self):
        graph = {"nodes": ["X"], "edges": [{"source": "X", "target": "X"}]}
        self.assertEqual(analyze_graph(graph)["cycles"], [["X"]])
        self.assertEqual(analyze_graph(graph)["conservation"], "UNKNOWN")
        self.assertEqual(analyze_graph(graph | {"edges": []})["conservation"], "UNKNOWN")
