import tempfile
import unittest

from smater_rplm.demo import demo


class Demo(unittest.TestCase):
    def test_revision_reopen_and_uncertainty(self):
        with tempfile.TemporaryDirectory() as path:
            a = demo(path,"base")
            self.assertEqual(a["result"]["motor"],"A")
            b = demo(path,"revised")
            self.assertEqual(b["result"]["motor"],"B")
            self.assertAlmostEqual(b["result"]["input_kw"],80/9)
            self.assertEqual(a["power_job"],b["power_job"])
            self.assertEqual(b["calls"],2)
            self.assertEqual(demo(path,"revised")["calls"],2)
            self.assertEqual(demo(path,"unreadable")["status"],"BLOCKED")
