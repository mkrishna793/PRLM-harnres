"""Exercise real PDF rendering, recursion and the operator turn boundary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf as fitz

from smater_ops.controller import EngineeringSession
from smater_ops.vision_turn import VisionTurn
from smater_rplm.runtime import Reply
from tests.test_engineering_runtime import Local,work,finish,plan,memo


class PageGateway(Local):
    def __init__(self,folder,steps):
        super().__init__(steps)
        self.folder=folder
        self.counts=[]
        self.notices=[]

    def __call__(self,text,maximum):
        original=super().__call__(text,maximum)
        request=dict(context=json.loads(text),id=f"{len(self.frames):048x}",max_reply_bytes=maximum)
        turn=VisionTurn(self.folder,request)
        self.notices.append(turn.packet(request)["smater"])
        self.counts.append(len(self.images(text)))
        reply=turn.route(dict(id=request["id"],answer=original.data))
        return Reply(reply["answer"],original.tokens,0)


class RecursiveVision(unittest.TestCase):
    def test_actual_child_views_return_to_parent_and_finish(self):
        with TemporaryDirectory() as path:
            home=Path(path)
            src=home/"src"
            src.mkdir()
            (src/"spec.txt").write_text("Supply must be 24 V. Coil resistance 2 ohm. Max current 15 A.")
            with fitz.open() as pdf:
                for i in range(5):
                    page=pdf.new_page(width=250,height=250)
                    page.insert_text((20,60),f"view {i+1}")
                pdf.save(src/"drawing.pdf")
            views=[dict(op="focus",path="drawing.pdf",page=i+1,bbox=[10,20,140,95],dpi=80)
                   for i in range(5)]
            def calc(f):
                items={entry["quote"]:entry["id"] for entry in memo(f)["hits"]}
                return plan("calc",name="supply",kind="dc",
                    inputs=dict(v=items["24 V"],r=items["2 ohm"]),limits={"current":["<=",items["15 A"]]})
            def report(f):
                hits=f["children"][-1]["result"]["hits"]
                return dict(action="finish",answer="Read the supply.",refs=[hits[0]["ref"]])
            gateway=PageGateway(home,[plan("subagent",question="Inspect the drawing and find supply"),
                dict(action="plan",jobs=views),plan("next_views"),plan("next_views"),
                plan("search",query="Supply"),report,work(),calc,finish])
            with EngineeringSession(src,home/"controller/workspace",gateway=gateway) as session:
                out=session.solve("Calculate DC power and check current")
                self.assertEqual(out["status"],"DONE",out)
                self.assertEqual(gateway.counts[2:5],[2,2,1])
                self.assertEqual([n["views_left"] for n in gateway.notices[2:5]],[3,1,0])
                self.assertTrue(all(n["role"]=="reason" for n in gateway.notices[1:6]))
                self.assertEqual(gateway.notices[6]["role"],"root")
                self.assertEqual(session.trace()["max_reason_depth"],1)
                self.assertEqual(session.trace()["tools"]["focus"],5)
                self.assertEqual(out["result"]["checks"]["closed"],3)
