import json
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from smater_rplm.decision_channel import LocalDecisionGateway, pending, respond


class DecisionChannelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "channel"
        self.g = LocalDecisionGateway(self.folder, "task-1", timeout=4)
        self.g.prompt = "Choose next step"
        self.text = '{"frame":{"children":[]}}'
        self.pool = ThreadPoolExecutor(4)
        self.addCleanup(self.pool.shutdown)

    def request(self, maximum=128):
        future = self.pool.submit(self.g, self.text, maximum)
        end = time.monotonic() + 2
        while time.monotonic() < end:
            packet = pending(self.folder)
            if packet is not None:
                return future, packet
            if future.done():
                future.result()
            time.sleep(0.01)
        self.fail("request never opened")

    def test_roundtrip_and_audit(self):
        self.assertIsNone(pending(self.folder))
        png = b"\x89PNG\r\n\x1a\ncontent"
        self.g.images = lambda text: [png]
        future, packet = self.request()
        self.assertEqual(packet["run_id"], "task-1")
        self.assertEqual(packet["context"], json.loads(self.text))
        self.assertEqual(packet["instructions"], self.g.prompt)
        self.assertEqual(Path(packet["images"][0]).read_bytes(), png)
        answer = {"action": "finish", "answer": "μ"}
        respond(self.folder, packet["id"], answer)
        self.assertEqual(future.result().data, answer)
        self.assertIsNone(pending(self.folder))
        self.assertEqual(self.g.usage["calls"], 1)
        self.assertIsNone(self.g.usage["input_tokens"])
        self.assertIsNone(self.g.usage["cost_micros"])
        with sqlite3.connect(self.folder/"decisions.sqlite3") as db:
            record = db.execute("SELECT state, length(request_hash), length(reply_hash) FROM decisions").fetchone()
        self.assertEqual(record, ("consumed",64,64))
        next_future, next_packet = self.request()
        self.assertNotEqual(next_packet["id"], packet["id"])
        with self.assertRaises(ValueError):
            respond(self.folder, packet["id"], answer)
        respond(self.folder, next_packet["id"], {})
        next_future.result()

    def test_concurrent_once_and_utf8_limits(self):
        future, packet = self.request(9)
        for wrong in ({"x":"μμ"}, {"x":float("nan")}, ["list"], None):
            with self.assertRaises(ValueError):
                respond(self.folder, packet["id"], wrong)
        with self.assertRaises(ValueError):
            respond(self.folder, "../../bad", {})
        with self.assertRaises(ValueError):
            self.g(self.text, 9)
        with self.assertRaises(ValueError):
            LocalDecisionGateway(self.folder, "other")
        calls = [self.pool.submit(respond, self.folder, packet["id"], {"x":n}) for n in (1,2)]
        self.assertEqual(sum(isinstance(f.exception(), ValueError) for f in calls),1)
        self.assertIn(future.result().data["x"], (1,2))

    def test_cancel_timeout_and_symlink(self):
        self.g.stopped = threading.Event()
        future, packet = self.request()
        self.g.stopped.set()
        with self.assertRaises(TimeoutError):
            future.result(2)
        self.assertIsNone(pending(self.folder))
        with self.assertRaises(ValueError):
            respond(self.folder, packet["id"], {})
        self.g.stopped.clear()
        self.g.deadline = time.monotonic()+0.1
        with self.assertRaises(TimeoutError):
            self.g(self.text, 128)
        self.assertIsNone(pending(self.folder))
        link = self.folder.parent / "link"
        link.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            pending(link)

    def test_reject_modified_image_and_db_link(self):
        self.g.stopped = threading.Event()
        self.g.images = lambda text: [b"\x89PNG\r\n\x1a\ntest"]
        future, request = self.request()
        Path(request["images"][0]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            respond(self.folder, request["id"], {})
        self.g.stopped.set()
        with self.assertRaises(TimeoutError):
            future.result(2)
        self.g.stopped.clear()
        path = self.folder/"decisions.sqlite3"
        path.rename(self.folder/"retired")
        path.symlink_to(self.folder/"retired")
        self.g.deadline = time.monotonic()+0.2
        with self.assertRaises(ValueError):
            self.g(self.text, 9)
