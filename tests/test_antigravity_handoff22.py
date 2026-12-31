"""A new model may take a deliberately released, untouched task only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from examples.local_solver import Guarded, ResilientCampaign
from examples.antigravity_mcp import RULES
from tests.test_phase19 import FakeQueue


class Handoff(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.c = ResilientCampaign(self.home, lambda: [{"id":str(i+1)} for i in range(29)], Mock(), FakeQueue)
        self.addCleanup(self.c.close)
        self.identity = dict(model="first", chat="old", intent="GO")
        self.g = Guarded(self.c, lambda *args:self.identity.copy())
        self.assertEqual(self.g.start("GO",False)["state"],"ready")
        self.c.queue.n=6
        self.c.queue.outcomes={str(n):"sealed" for n in range(1,6)}
        self.c._checkpoint()
        self.c.close()
        self.identity.update(model="second",chat="new",intent="RESUME")
        (self.home/"prepared-only.json").write_text(json.dumps({"verified":list(range(1,30))}))

    def release(self):
        from examples.local_solver import handoff_marker
        self.g.binding.write_text(json.dumps(handoff_marker(self.c)))

    def test_documents_reachable(self):
        status=self.g.status()
        self.assertIn("document", status["capabilities"])
        self.assertEqual("2.2", status["documents_version"])
        self.assertIn('manual(section="documents")', RULES)

    def test_release_once(self):
        self.assertEqual("model_mismatch",self.g.resume()["state"])
        self.release()
        s=self.g.status()
        self.assertTrue(s["model_change_ready"])
        self.assertFalse(s["same_model"])
        self.assertEqual((6,29,5),(s["task_number"],s["ready_through"],len(s["outcomes"])))
        for intent in ("","GO"):
            self.identity["intent"]=intent
            self.assertNotEqual("ready",self.g.resume()["state"])
        self.assertNotEqual("ready",self.g.start("GO",False)["state"])
        self.assertNotEqual("decision",self.g.next(0,False)["state"])
        self.identity["intent"]="RESUME"
        self.assertEqual("ready",self.g.resume()["state"])
        self.assertTrue(self.g.status()["same_model"])
        self.assertFalse(self.g.status()["model_change_ready"])
        self.assertEqual(self.c.queue.n,6)
        self.identity["model"]="first"
        self.assertEqual("model_mismatch",self.g.resume()["state"])

    def test_attempt_blocks_switch(self):
        self.release()
        (self.home/"attempts"/"6"/"partial").mkdir(parents=True)
        self.assertNotEqual("ready",self.g.resume()["state"])
        self.assertIsNone(self.c.queue)

    def test_stale_marker(self):
        self.release()
        state=json.loads(self.c.state.read_text())
        state["phase"]="run"
        self.c.state.write_text(json.dumps(state))
        self.assertNotEqual("ready",self.g.resume()["state"])
        self.assertIsNone(self.c.queue)

    def test_no_binding_is_not_permission(self):
        self.g.binding.unlink()
        self.assertEqual("missing_binding",self.g.resume()["state"])

