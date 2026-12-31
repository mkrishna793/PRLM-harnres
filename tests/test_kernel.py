import json
import math
import unittest

from smater_rplm.kernel import Kernel


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.kernel = self.enterContext(Kernel())

    def run_ok(self, source, **options):
        response = self.kernel.execute(source, **options)
        self.assertEqual(response["status"], "ok", response)
        self.assertEqual(json.loads(json.dumps(response)), response)
        return response

    def test_persistent_engineering_namespace_and_magics(self):
        self.run_ok("%precision 6\nshaft = Q_(8000, 'W')\neta = sp.Rational(4, 5)")
        answer = self.run_ok("float((shaft / float(eta)).to('kW').magnitude)")
        self.assertAlmostEqual(float(answer["result"]), 10.0)
        check = "bool(scipy.__version__ and np.isclose((1 * ureg.kW).to_base_units().magnitude, 1000))"
        self.assertEqual(self.run_ok(check)["result"], "True")

    def test_output_streams_cannot_forge_a_reply(self):
        answer = self.run_ok(
            "import os, sys\nos.write(1, b'{}\\n')\nprint('µm')\n"
            "print('warn', file=sys.stderr)\n4 * 8"
        )
        self.assertEqual((answer["stdout"], answer["stderr"], answer["result"]), ("µm\n", "warn\n", "32"))
        answer = self.run_ok("print('a'*100000)\n'b'*10000", max_chars=11)
        self.assertTrue(answer["truncated"])
        self.assertEqual(answer["stdout"], "a" * 11)
        self.assertLessEqual(len(answer["result"]), 11)
        self.assertFalse(self.run_ok("42")["truncated"])

    def test_errors_are_reported_and_do_not_kill_session(self):
        self.run_ok("z = 9")
        for source, kind in (("z / 0", "ZeroDivisionError"), ("z = ", "SyntaxError"),
                             ("Q_(1,'kW').to('BTU')", "DimensionalityError")):
            response = self.kernel.execute(source)
            self.assertEqual(response["status"], "error")
            self.assertIn(kind, response["error"])
            self.assertEqual(response["result"], "")
        self.assertEqual(self.run_ok("z")["result"], "9")

    def test_restart_close_and_isolation(self):
        self.run_ok("secret_value = 42")
        with Kernel() as other:
            self.assertEqual(other.execute("'secret_value' in globals()")["result"], "False")
        self.kernel.restart()
        self.assertEqual(self.run_ok("'secret_value' in globals()")["result"], "False")
        self.kernel.close()
        self.kernel.close()
        with self.assertRaises(RuntimeError):
            self.kernel.execute("1")

    def test_program_namespace_persists_until_restart(self):
        self.run_ok("from smater import rpl\nprogram = rpl.Program()\n"
                    "program.define('double', {'x':'W'}, 'W', '2*x', [[{'x':1},2],[{'x':2},4]], scope='Two equal loads')")
        self.assertEqual(float(self.run_ok("program.double(x=21)")["result"]),42)
        self.kernel.restart()
        self.assertEqual(self.run_ok("'program' in globals()")["result"],"False")

    def test_timeout_and_worker_exit_discard_state(self):
        self.run_ok("marker = 7")
        self.assertEqual(self.kernel.execute("import time; time.sleep(5)", timeout=0.1)["status"], "timeout")
        self.assertEqual(self.run_ok("'marker' in globals()")["result"], "False")
        self.assertEqual(self.kernel.execute("import os; os._exit(3)")["status"], "crashed")
        self.assertEqual(self.run_ok("21 * 2")["result"], "42")

    def test_reject_bad_limits(self):
        for opts in ({"timeout": 0}, {"timeout": math.nan}, {"timeout": math.inf},
                     {"max_chars": -1}, {"max_chars": 1.5}):
            with self.assertRaises(ValueError):
                self.kernel.execute("pass", **opts)
