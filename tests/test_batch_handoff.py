"""Private, synthetic acceptance coverage for a controller, mailbox and review child."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from smater_ops.controller import EngineeringSession
from smater_ops.vision_turn import VisionTurn
from smater_rplm.decision_channel import LocalDecisionGateway, pending, respond
from tests.test_antigravity_upgrades import Local, memo, plan
from tests.test_delivery_batches import Sandbox, chain


class Handoff(unittest.TestCase):
    def test_live_mailbox_large_valid_reply_and_oversized_retry(self):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
            channel=LocalDecisionGateway(Path(tmp)/"channel","synthetic",timeout=6)
            future=pool.submit(channel,'{"frame":{"inputs":{},"children":[]}}',24576)
            for _ in range(100):
                packet=pending(Path(tmp)/"channel")
                if packet:
                    break
                time.sleep(.01)
            self.assertTrue(packet)
            turn=VisionTurn(Path(tmp),packet)
            self.assertEqual(turn.limit,24576)
            with self.assertRaises(ValueError):
                respond(Path(tmp)/"channel",packet["id"],{"action":"hold","reason":"Δ"*13000})
            answer=plan("python",spec=dict(code="v=3\n#"+"a"*17000,tests="assert v==3"))
            respond(Path(tmp)/"channel",packet["id"],answer)
            self.assertEqual(future.result(timeout=4).data,answer)

    def test_end_to_end_serial_build_and_separate_review(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            project=base/"src"
            project.mkdir()
            (project/"design.md").write_text("Load 24 kN.")
            dest=base/"documents.zip"
            remote=Sandbox(base)
            def register(f):
                hit=memo(f)["hits"][0]["id"]
                return dict(action="plan",jobs=[
                    dict(op="cite",name="load",id=hit),
                    dict(op="work",items=[dict(name="load",kind="source"),
                        dict(name="archive",kind="file",target=str(dest))])])
            def finish(f):
                ref=next(c["result"]["refs"][0] for c in f["children"] if c["result"].get("refs"))
                return dict(action="finish",answer="Checked archive.",outputs=[str(dest)],refs=[ref])
            def approve(f):
                return dict(action="finish",answer="Independent readback.",verdict="PASS",
                            refs=[f["children"][0]["result"]["hits"][0]["ref"]])
            model=Local([register,chain(dest),finish,plan("search",query="Load"),
                plan("python",spec=dict(code="from zipfile import ZipFile\nb=OUT[0].read_bytes()",
                    tests="assert len(b)>1\nwith ZipFile(OUT[0]) as z: assert z.read('value.csv')==b'1'")),
                approve,finish])
            with EngineeringSession(project,base/"work",gateway=model,remote=remote,
                                    require_files=False, expected=[str(dest)],require_physics=False) as session:
                result=session.solve("Check file setup, re-issue the sheet and deliver a ZIP.")
            self.assertEqual(result["status"],"DONE",str(result)[:180])
            self.assertEqual(result["result"]["delivery"]["review"],"PASS")
            self.assertEqual(remote.calls,1)
            self.assertEqual(remote.reviews,1)

    def test_twelve_real_search_refs_to_one_read_turn(self):
        from examples.antigravity_mcp import render
        with TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            project=base/"data"
            project.mkdir()
            for i in range(12):
                text="Pressure test record. "+"Group A "*100+f"ENDMARKER{i:02d}"
                (project/f"Zone{i:02d}.txt").write_text(text)
            def read(f):
                hits=f["children"][-1]["result"].get("hits",[])
                self.assertEqual(len(hits),12)
                return dict(action="plan",jobs=[dict(op="read",ref=x["ref"]) for x in hits])
            model=Local([plan("memo",key="units",kind="decision",value="Preserve units"),
                         plan("search",query="Pressure",limit=12),read,dict(action="hold",reason="done")])
            with EngineeringSession(project,base/"work",gateway=model) as session:
                session.solve("Find design data")
                msg=render(dict(state="decision",id="0"*48,context=dict(frame=model.frames[-1]),
                                instructions=session.gateway.prompt,smater=dict(role="root")))[0].text
            self.assertIn("Preserve units",msg)
            self.assertLessEqual(len(msg.encode()),25600)
            for i in range(12):
                self.assertIn(f"ENDMARKER{i:02d}",msg)
