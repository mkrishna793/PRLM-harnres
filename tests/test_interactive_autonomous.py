"""Synthetic PLE transfer and local decisions through the real controller."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from smater_rplm.autonomous import AutonomousSession, _run_transport
from smater_rplm.runtime import Reply


OUTPUT = "/filesystem/example/output/answer.csv"


class Decisions:
    model = "codex-interactive"
    rates = (0, 0, 0)
    url = SimpleNamespace(hostname="localhost")

    def __init__(self):
        self.usage = {"calls": 0, "request_bytes": 0}

    def __call__(self, text, maximum):
        self.usage["calls"] += 1
        self.usage["request_bytes"] += len(text.encode())
        frame = json.loads(text)["frame"]
        children = frame["children"]
        review = frame["inputs"].get("role") == "delivery_review"
        if not children:
            result = dict(action="plan", jobs=[dict(op="search", query="limit")])
        elif len(children) == 1:
            spec = dict(code="readback()" if review else "write()", tests="verify()",
                        artifacts=[] if review else [OUTPUT])
            result = dict(action="plan", jobs=[dict(op="python", spec=spec)])
        else:
            result = dict(action="finish", answer="12 kN",
                          refs=[children[0]["result"]["hits"][0]["ref"]])
            result.update({"verdict": "PASS"} if review else {"outputs": [OUTPUT]})
        return Reply(result, len(text.encode()) + len(json.dumps(result)), 0)


class LocalControllerTest(unittest.IsolatedAsyncioTestCase):
    async def test_local_decisions_exercise_delivery_and_review_without_a_provider(self):
        gateway = Decisions()
        client = AsyncMock()
        client.start.return_value = dict(instruction="Write the lateral limit to " + OUTPUT,
                                         limits={"agent_timeout_sec": 120})

        async def mirror(client, inputs, **kwargs):
            inputs.mkdir()
            (inputs / "load.txt").write_text("Load limit 12 kN")
            return {}

        remote = Mock(return_value=dict(status="PASS", tests="PASS", artifacts=[
            dict(path=OUTPUT, size=9, sha256="d" * 64)]))
        remote.review.return_value = dict(status="PASS", tests="PASS", artifacts=[],
                                          readback=["d" * 64])
        with (
            TemporaryDirectory() as folder,
            patch.dict(os.environ, {"SMATER_INPUT_MICROS": "must-not-read",
                                    "SMATER_BUDGET_MICROS": "must-not-read"}),
            patch("smater_rplm.hosted.HostedModel.__init__", side_effect=AssertionError("hosted")),
            patch("smater_rplm.transfer.mirror", mirror),
            patch("smater_rplm.isolation.RemoteKernel", return_value=remote),
            patch("smater_rplm.transfer.verify_outputs") as integrity,
            patch("smater_rplm.artifact_checks.check_files",
                  return_value=[dict(format="csv")]) as formats,
        ):
            await _run_transport(client, Path(folder), gateway=gateway, session_factory=AutonomousSession)
            trace = json.loads((Path(folder) / "run.json").read_text())
        client.done.assert_awaited_once_with("12 kN")
        client.usage.assert_not_called()
        remote.assert_called_once()
        remote.review.assert_called_once()
        integrity.assert_awaited_once()
        formats.assert_awaited_once()
        self.assertEqual(trace["model"], gateway.model)
        self.assertTrue(trace["handoff"])
        self.assertTrue(trace["integrity_verified"])
        self.assertEqual(trace["usage"], gateway.usage)
        # The parent confirms delivery once more when review returns.
        self.assertEqual(trace["usage"]["calls"], 7)
        self.assertEqual(trace["model_calls"], 7)
        self.assertEqual(trace["reason_edges"], 1)
        self.assertTrue(gateway.stopped.is_set())
