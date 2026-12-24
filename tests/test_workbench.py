import json
import unittest
from smater_rplm.kernel import Kernel

class Workbench(unittest.TestCase):
    def test_new_kernel(self):
        with Kernel() as k:
            value = k.execute("eng.optimize({'c':[2], 'bounds':[[1,3]], 'constraints':[]})['cost']")
            self.assertEqual(value["status"],"ok",value)
            self.assertAlmostEqual(float(value['result']),2)
            graph = k.execute("eng.graph({'nodes':['A','B'],'edges':[{'source':'A','target':'B','flow':1}], 'injections':{'A':1,'B':-1}})['order']")
            self.assertIn("A",graph['result'])
            self.assertEqual(k.execute("eng.verify({'quantities':{'x':{'value':5,'unit':'kW'},'y':{'value':7,'unit':'kW'}},'rules':[{'left':'x','op':'<=','right':'y','id':'r','source':'spec'}]})['status']")["result"],"'PASS'")

    def test_tool_data_only(self):
        with Kernel() as k:
            with self.assertRaises(ValueError):
                k.tool("exec", {"code":"print(5)"})
            out = k.tool("code", {"source":"def solve(x): return x+1",
                                  "cases":[{"inputs":{"x":1},"expected":2},{"inputs":{"x":2},"expected":3}]})
            self.assertTrue(out["ok"])
            self.assertFalse(k.tool("code",{"source":"def solve(x): return open(x)", "cases":[{"inputs":{"x":0},"expected":1}]})["ok"])
