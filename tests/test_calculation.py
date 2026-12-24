import tempfile
import unittest

from smater_rplm.calculation import register_calculation
from smater_rplm.runtime import Runtime, Task, Plan


class RecipeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name

    def test_reusable_thermal_equation(self):
        rt = Runtime(self.path)
        register_calculation(rt, "heat", """
p = Q_(inputs['flow'], 'kg/s') * Q_(4.18, 'kJ/(kg*K)') * Q_(5, 'delta_degC')
result = {'kW': p.to('kW').magnitude}
""")
        row = rt.run(Task("heat", {"flow":2}))
        self.assertAlmostEqual(row["result"]["kW"], 41.8)
        self.assertEqual(rt.budget.status()["spent"]["calls"],0)

    def test_unit_error_blocks(self):
        rt = Runtime(self.path)
        register_calculation(rt, "wrong", "result = {'x': Q_(1,'kW').to('kWh').magnitude}")
        row = rt.run(Task("wrong"))
        self.assertEqual(row["status"], "BLOCKED")
        self.assertIn("DimensionalityError", row["reason"])

    def test_new_recipe_invalidates_ancestors(self):
        def project(k):
            rt = Runtime(self.path)
            register_calculation(rt, "scale", "result = {'v': inputs['x'] * %s}" % k)
            rt.operation("report", children={"scale"})(
                lambda f: f.children[0]["result"] if f.children else Plan([Task("scale", {"x":3})]))
            return rt
        old = project(2).run(Task("report"))
        self.assertEqual(old["result"], {"v": 6})
        self.assertEqual(project(2).run(Task("report"))["id"], old["id"])
        fresh = project(3)
        self.assertEqual(fresh.scheduler.get(old["id"])["status"], "STALE")
        self.assertEqual(fresh.run(Task("report"))["result"], {"v":9})

    def test_no_silent_approval(self):
        rt = Runtime(self.path)
        register_calculation(rt, "check", "result={'valid': False}",
                             verify=lambda frame,result: result["valid"])
        self.assertEqual(rt.run(Task("check"))["status"],"BLOCKED")
