"""Transport selection, local worker lifecycle, and optional live parity."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

from smater_rplm import _ompython, simulation as sim


class HeaterTransportTests(unittest.TestCase):
    def setUp(self):
        self.spec = sim.example("openmodelica")

    @patch("smater_rplm.simulation.shutil.which", return_value="/fake/bin/omc")
    def test_transport_uses_only_the_shared_generated_model(self, _which):
        inputs = []

        def capture(command, cwd):
            inputs.append((command, (cwd / "Heater.mo").read_text(), (cwd / "run.mos").read_text()))
            raise ValueError("stopped before launch")

        with patch.object(sim, "_run", capture):
            for selection in ({}, {"transport": "cli"}, {"transport": "ompython"}):
                result = sim.execute("openmodelica", self.spec | selection)
                self.assertIn("stopped before launch", result.get("reason", ""))
        self.assertEqual(inputs[0][0], ["/fake/bin/omc", "run.mos"])
        self.assertEqual(inputs[0], inputs[1])
        self.assertEqual(inputs[2][0][:2], [sys.executable, "-I"])
        self.assertEqual(inputs[2][1:], inputs[0][1:])

    @patch("smater_rplm.simulation._run")
    def test_rejects_untrusted_fields_before_launch(self, run):
        for value in ("other", "ompython;quit()", None, [], 12):
            result = sim.execute("openmodelica", dict(self.spec, transport=value))
            self.assertEqual(result["status"], "UNKNOWN")
        result = sim.execute("openmodelica", dict(self.spec, transport="ompython", script="foo.mos"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(sim.execute("xyce", dict(sim.example("xyce"), transport="cli"))["status"], "UNKNOWN")
        run.assert_not_called()

    @patch("smater_rplm.simulation.shutil.which", return_value="/fake/bin/omc")
    def test_session_failure_never_falls_back_to_cli(self, _which):
        with patch.object(sim, "_run", side_effect=ValueError("session failed")) as run:
            result = sim.execute("openmodelica", dict(self.spec, transport="ompython"))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("session failed", result["reason"])
        self.assertIn("OMPython", result["reason"])
        run.assert_called_once()
        self.assertFalse(Path(run.call_args.args[1]).exists())

    def test_worker_closes_session_on_error(self):
        wrapper = Mock()
        send = wrapper.OMCSessionLocal.return_value.sendExpression
        send.side_effect = [RuntimeError("failed"), None]
        with patch.dict(sys.modules, OMPython=wrapper), patch.dict(os.environ):
            with self.assertRaisesRegex(RuntimeError, "failed"):
                _ompython.main("/fake")
        self.assertEqual(send.call_args_list, [call('runScript("run.mos")', parsed=False),
                                               call("quit()")])

    @unittest.skipUnless(os.getenv("SMATER_TEST_OMPYTHON") == "1",
                         "requires OMPython, omc and permission to bind a local socket")
    def test_live_transport_parity(self):
        cli = sim.execute("openmodelica", self.spec)
        session = sim.execute("openmodelica", dict(self.spec, transport="ompython"))
        for result in (cli, session):
            self.assertEqual(result["status"], "PASS", result.get("reason"))
        self.assertEqual(session["transport"], "ompython")
        for key in ("parameters", "points_checked", "samples", "max_abs_error"):
            self.assertEqual(session[key], cli[key], key)
