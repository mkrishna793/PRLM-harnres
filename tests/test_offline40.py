import unittest,os
from smater_rplm import instruments as lib

class Instruments(unittest.TestCase):
    def test_contract(self):
        self.assertIn('darcy',lib.discover('friction'))
        with self.assertRaises(ValueError):lib.batch([{'method':'__import__','inputs':{}}])
        with self.assertRaises(ValueError):lib.batch([{'method':'darcy','inputs':dict(Re=-1,roughness=0)}])
        with self.assertRaises(ValueError):lib.batch([{'method':'nq','inputs':dict(phi_deg='3')}])

    @unittest.skipUnless(os.environ.get('SMATER_TEST_PACK')=='yes','run once with optional offline pack')
    def test_all(self):
        for method in lib.CATALOG:
            with self.subTest(method=method):
                r=lib.batch([lib.example(method)],timeout=75)[0]
                self.assertTrue(r['ok'],r)
                self.assertTrue(lib.confirm(method,r['value']),r)
