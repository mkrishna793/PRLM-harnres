from pathlib import Path
import tempfile
import unittest

from smater_rplm.bench import evaluate, dev_inventory


class Bench(unittest.TestCase):
    def test_unavailable_kit_is_not_a_zero_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            official=dev_inventory(Path(tmp))
            self.assertIsNone(official["score"])
            self.assertEqual(official["graded"],0)

    def test_domain_battery(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=evaluate(Path(tmp)/"runs",Path(tmp))
            self.assertEqual(result["local"]["failed"],0)
            self.assertGreaterEqual(result["local"]["passed"],30)
            self.assertIsNone(result["official"]["score"])
            self.assertTrue((Path(tmp)/"runs"/"results.json").is_file())
