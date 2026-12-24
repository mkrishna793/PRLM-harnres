import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from smater_rplm.kernel import Kernel
from smater_rplm import engines
from smater_rplm.assurance import example

class Bridge(unittest.TestCase):
    def test_inventory_and_examples(self):
        rows=engines.inventory()
        self.assertEqual(set(rows),set('pyspice xyce openmodelica openmdao pyoptsparse pymoto calculix code_aster pymapdl build123d'.split()))
        for k in rows:
            self.assertIsInstance(engines.example(k),dict)
            self.assertIn('requirements',rows[k])
        with self.assertRaises(ValueError):
            engines.example('../fake')

    def test_kernel(self):
        with Kernel() as k:
            for domain in ('civil','structural','mechanical','electrical'):
                self.assertEqual(k.tool('assure',example(domain))['status'],'PASS')
            self.assertEqual(k.tool('engine',{'engine':'invalid','inputs':{}})['status'],'UNKNOWN')
            spec=engines.example('calculix')
            r=k.tool('engine',dict(engine='calculix',inputs=dict(spec,mode='deck')))
            self.assertEqual(r['status'],'UNKNOWN')
            self.assertNotIn('step_b64',r)
            with self.assertRaises(ValueError): k.tool('engine',{'bad':float('nan')})

    def test_no_deceptive_step(self):
        with TemporaryDirectory() as d:
            dest=Path(d)/'part.step'
            with self.assertRaises(ValueError):
                engines.write_step({'status':'UNKNOWN','step_b64':'abc'},dest)
            self.assertFalse(dest.exists())
