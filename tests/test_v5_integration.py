import subprocess
import sys
import unittest

from smater_rplm import rlb, sdk


def operations():
    return [
        dict(
            requirement="plant energy",
            name="electric",
            fields={"v": "V", "i": "A"},
            expr="v*i",
            unit="W",
            mutant="v*i*3",
            examples=[[{"v": 12, "i": 2}, 24], [{"v": 10, "i": 5}, 50]],
            cases=[{"v": 24, "i": 2}],
        ),
        dict(
            requirement="cost",
            name="hourly",
            fields={"p": "kW", "h": "h"},
            expr="p*h",
            unit="kWh",
            mutant="2*p*h",
            examples=[[{"p": 1, "h": 2}, 2], [{"p": 3, "h": 2}, 6]],
            cases=[{"p": {"from": "plant energy"}, "h": 10}],
        ),
    ]


class Integration(unittest.TestCase):
    def test_automatic_graph(self):
        a = rlb.solve(operations())
        self.assertEqual(a["graph"]["version"], "3.2")
        self.assertEqual(a["graph"]["edges"], [["plant energy", "cost"]])
        self.assertEqual(rlb.replay(a), a)
        a["graph"]["edges"] = []
        self.assertRaises(ValueError, rlb.replay, a)

    def test_offline_distribution(self):
        code = (
            sdk.bootstrap()
            + "\nfrom smater import rlb, __version__\nassert __version__=='5.2.0' and rlb.VERSION=='3.2'\n"
        )
        code += "assert rlb.solve(" + repr(operations()) + ")['graph']['nodes']==2\n"
        p = subprocess.run(
            [sys.executable, "-IB", "-"],
            input=code,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(p.returncode, 0, p.stderr[-380:])

    def test_genuine_isolated_cell(self):
        import tempfile
        from smater_rplm import _isolate_worker

        with tempfile.TemporaryDirectory() as root:
            code = """from smater import rlb
from pathlib import Path
Path('source.txt').write_text('7.1 Limit 1 kW')
p=rlb.understand('Maximum power')
p.source('cap','source.txt','7.1','Limit 1 kW',1,'kW')
p.input('u',240,'V',reason='measured').input('i',2,'A',reason='measured')
p.assume(supply='dc').derive('power','dc_power',voltage='u',current='i')
p.limit('rating','power','<=','cap').cover('r1','rating')
p.reference('power',{'base':[480,'W']},method='meter')
v=rlb.verify(rlb.optimize(rlb.explore(p)))
path=rlb.compile(v, 'out.zip')
proof=rlb.seal(v,path)
"""
            result = _isolate_worker.run(
                dict(
                    code=code,
                    tests="assert proof['ok'] and len(proof['members'])==3",
                    artifacts=[],
                    timeout=20,
                    sdk_v2=sdk.bundle(),
                ),
                root,
            )
            self.assertEqual(result["status"], "PASS", str(result)[:560])

    def test_bound_study_as_graph_input(self):
        rlb._active["load"] = ("kW", [1.2])
        rlb._lineage["load"] = {
            "binding": "x",
            "refs": ["source"],
            "unit": "kW",
            "values": [1.2],
        }
        self.addCleanup(rlb._active.clear)
        self.addCleanup(rlb._lineage.clear)
        p = rlb.understand("Compare duty")
        rlb.attach(p, "power", "load", unit="W")
        p.cover("r1", "power")
        self.assertEqual(p.explain("power")["power"]["value"], 1200)
        rlb._lineage["load"]["binding"] = "different"
        with self.assertRaises(ValueError):
            rlb.check_binding(p)

    def test_checked_wires(self):
        x = operations()
        observed = {"plant energy": {"values": [48]}, "cost": {"values": [41]}}
        self.assertRaises(ValueError, rlb.execution_graph, x, observed)
