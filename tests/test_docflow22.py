import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from smater_ops.controller import EngineeringSession
from smater_ops.documents22 import Documents
from smater_rplm._isolate_worker import run
from tests.test_antigravity_upgrades import Local, memo, plan
from tests.test_delivery_batches import Sandbox


class Flow(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.room = self.base / "inputs"
        self.room.mkdir()
        (self.room / "loads.md").write_text("4.2 Rating\nLoad 24 kN.")
        self.out = self.base / "out.zip"

    def test_complete(self):
        def register(f):
            hit = memo(f)["hits"][0]["id"]
            return dict(
                action="plan",
                jobs=[
                    dict(op="cite", name="load", id=hit),
                    dict(
                        op="work",
                        items=[
                            dict(name="load", kind="source"),
                            dict(name="package", kind="file", target=str(self.out)),
                        ],
                    ),
                ],
            )

        def finish(f):
            ref = next(c["result"]["refs"][0] for c in f["children"] if c["result"].get("refs"))
            return dict(action="finish", answer="Reissued.", outputs=[str(self.out)], refs=[ref])

        def approve(f):
            return dict(
                action="finish",
                answer="Verified contents.",
                verdict="PASS",
                refs=[f["children"][0]["result"]["hits"][0]["ref"]],
            )

        docs = dict(
            action="plan",
            jobs=[
                dict(
                    op="document",
                    action="build",
                    archive=str(self.out),
                    files=[
                        dict(
                            path="memo.pdf",
                            data=dict(
                                title="Schedule",
                                sections=[dict(text="Rated load [loads.md | p.1 | 4.2 | 24 kN]")],
                            ),
                        ),
                        dict(path="loads.csv", data=[{"id": "A", "kN": 24}]),
                    ],
                )
            ],
        )
        gate = plan(
            "document",
            action="register",
            contract={
                "minimum": {"memo.pdf": 1},
                "files": ["memo.pdf", "loads.csv"],
                "schedules": {
                    "loads.csv": {
                        "id": "id",
                        "expected": ["A"],
                        "columns": {"id": {"type": "str"}, "kN": {"type": "number", "max": 25}},
                    }
                },
            },
        )
        model = Local(
            [
                register,
                gate,
                docs,
                finish,
                plan("search", query="Load"),
                plan(
                    "python",
                    spec=dict(
                        code="from zipfile import ZipFile\nb=OUT[0].read_bytes()",
                        tests="assert len(b)>1\nwith ZipFile(OUT[0]) as z: assert z.read('memo.pdf').startswith(b'%PDF')",
                    ),
                ),
                approve,
                finish,
            ]
        )

        class Reader(Sandbox):
            reads = 0

            def document_bytes(self, item):
                self.reads += 1
                return Path(item["path"]).read_bytes()

        remote = Reader(self.base)
        with EngineeringSession(
            self.room,
            self.base / "work",
            gateway=model,
            remote=remote,
            require_files=False, expected=[str(self.out)],
            require_physics=False,
        ) as session:
            result = session.solve("Reissue the schedule in the requested zip.")
        self.assertEqual(result["status"], "DONE", str(result)[:280])
        self.assertGreater(remote.reads, 0)
        self.assertEqual(remote.calls, 1)
        self.assertEqual(remote.reviews, 1)

    def test_enforced_budget(self):
        from smater_ops.documents22 import child_cap

        self.assertIsNone(child_cap({"subtask": True, "role": "delivery_review"}, 200))
        self.assertIsNone(child_cap({}, 80))
        self.assertLess(child_cap({"subtask": True}, 8), child_cap({"subtask": True}, 120))
        self.assertLessEqual(child_cap({"subtask": True}, 400), 10)

    def test_readback_mismatch(self):
        class K:
            def document_bytes(_, item):
                return b"changed"

        service = Documents(None, K())
        with self.assertRaisesRegex(ValueError, "changed"):
            service.inspect([dict(path="paper.pdf", sha256="wrong")])

    def test_contract_invalid(self):
        svc = Documents(None, None)
        svc.contract_path = self.base / "contract.json"
        with self.assertRaises(ValueError):
            svc.tool(dict(action="register", contract={"schedules": {"x.csv": {"id": "tag"}}}))
        self.assertFalse(svc.contract_path.exists())

    def test_large_package(self):
        from smater_rplm.isolation import RemoteKernel

        class K:
            def _submit(_, spec, review):
                return run(dict({"artifacts": [], "tests": "", "timeout": 10}, **spec), str(self.base))

        kernel = K()
        kernel.products = None
        kernel.allowed_paths = []
        kernel.client = SimpleNamespace(limits={})
        srv = Documents(None, kernel)
        import os

        blob = os.urandom(78000)
        spec = srv.cell(["/app/output/test.zip"], [blob])["spec"]
        token, blobs = next(iter(kernel.document_payloads.values()))
        tmp = self.base / "stage"
        from unittest.mock import patch

        import smater_rplm.isolation as isol

        with patch.object(isol, "_prepare", return_value=({}, "")):
            RemoteKernel._stage_documents(kernel, spec, token, blobs)
        output = self.base / "large.zip"
        spec["artifacts"] = [str(output)]
        self.assertEqual(kernel._submit(spec, None)["status"], "PASS")
        self.assertEqual(output.read_bytes(), blob)

    def test_scoped_recall(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("CREATE TABLE jobs(id,task,status);CREATE TABLE waits(parent,child);")
        children = []
        for i, tool in enumerate(["read", "search", "guide"]):
            id = str(i) * 32
            task = json.dumps({"op": "tool", "inputs": {"op": tool, "save_as": "loads"}})
            db.execute("INSERT INTO jobs VALUES(?,?,'DONE')", (id, task))
            db.execute("INSERT INTO waits VALUES(?,?)", ("root" if i != 2 else "hidden", id))
            if i != 2:
                children.append(dict(id=id, op="tool"))
        host = SimpleNamespace(_job="root", rt=SimpleNamespace(db=SimpleNamespace(tx=lambda: db)))

        def resolve(ref):
            return EngineeringSession._resolve_recalls(
                host, SimpleNamespace(children=children), [dict(op="recall", job=ref)]
            )[0]["job"]

        self.assertEqual(resolve("read:loads"), "0" * 32)
        self.assertEqual(resolve("1" * 12), "1" * 32)
        for ref in ("loads", "guide:loads", "2" * 32, "0" * 8):
            with self.assertRaises(ValueError):
                resolve(ref)
