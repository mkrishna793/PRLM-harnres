"""Verify the controller on novel, file-only and connected projects."""
import unittest
from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace as Obj

from smater_ops.controller import EngineeringSession
from smater_ops.vision_turn import VisionTurn
from smater_ops.turn_state import application_intent, delivery_state, advice
from smater_rplm.autonomous import delivery_job


class DeliveryTests(unittest.TestCase):
    def test_application_intent(self):
        for text in ("A missing file scores zero.\n\n# Issue the updated drawing",
                     "Check file setup, the per-sheet re-issue.",
                     "Update the issue log and prepare a PDF file.",
                     "Do not create a ticket. Supply an estimate.",
                     "Submit a ZIP containing the issue plan."):
            self.assertFalse(application_intent(text, connected=False), text)
            self.assertFalse(application_intent(text, connected=True), text)
        self.assertTrue(application_intent("Create a work package in OpenProject.", connected=True))
        self.assertTrue(application_intent("Close ticket #123", connected=True))
        self.assertTrue(application_intent("Open a new issue in OpenProject.", connected=False))
        self.assertTrue(application_intent("Update the status of work package 73.", connected=True))

    def test_no_readback_without_effects(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("create table jobs(task text, result text, status text)")
            s=object.__new__(EngineeringSession)
            s.rt=Obj(db=Obj(tx=lambda:nullcontext(db)))
            s.book=Obj(state=lambda *_:dict(total=1,open=0,kinds=['file']),citations=lambda:set())
            s.graph=Obj(query=lambda **_:dict(status='OK'))
            s.readbacks={}
            s.numeric=False
            s.count=0
            frame=Obj(children=[],answer={'refs':[]})
            s.external=application_intent("Deliver a file.\nIssue a report.",connected=False)
            self.assertIsNone(s._gate(frame)[1])
            s.external=True
            self.assertIn("readback",s._gate(frame)[1])
            s.external=False
            db.execute("""insert into jobs values ('{"inputs":{"op":"mcp","spec":{"tool":"create_record"}}}', '{}', 'DONE')""")
            self.assertIn("readback",s._gate(frame)[1])
            db.execute("delete from jobs")
            db.execute("""insert into jobs values ('{}','{"tool":"python","status":"UNKNOWN"}','DONE')""")
            self.assertIn("readback",s._gate(frame)[1])

    def test_sticky_summary(self):
        row={'id':'a','result':{'tool':'python','status':'PASS','artifacts':[{'path':'/out/a.csv','sha256':'a'*64}]}}
        rejection={'id':'b','result':{'tool':'feedback','reason':'Deliverable lacks an observed source'}}
        old=[row,rejection]+[{'id':str(i),'result':{'tool':'search','text':'x'*1000}} for i in range(50)]
        status=delivery_state(old)
        self.assertEqual(status['manifest_job'],'a')
        self.assertEqual(status['feedback_job'],'b')
        self.assertIn('observed source',status['blocker'])
        self.assertEqual(delivery_state(old+[dict(row,id='c')])['manifest_job'],'c')
        self.assertLess(len(str(status)),610)
        self.assertIn('recall',advice(old,status))
        self.assertFalse(delivery_state([]))

    def test_warning_prioritizes_root_steps(self):
        v=Obj(role='root',is_child=False,review=False,views=[],error=None,
              budget={'steps_used':59,'steps_left':5,'calls_left':25,'fanout_left':300,'jobs_left':768})
        info=VisionTurn.packet(v,{})['smater']
        self.assertIn('budget_warning',info)
        self.assertIn('steps',info['budget_warning'])
        self.assertFalse(delivery_job({'op':'python','spec':{'code':'print(1)'}}))
        self.assertTrue(delivery_job({'op':'python','spec':{'artifacts':['/out/a.csv']}}))
        self.assertTrue(delivery_job({'op':'python','save_as':'analysis','spec':{'tests':'assert x==2'}}))


class AutomaticSessionTests(unittest.TestCase):
    def test_checked_calculation_and_memory_survive_next_turn(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tests.test_antigravity_upgrades import Local, plan, memo, last
        captured=[]
        def remote(spec):
            captured.append(spec)
            return dict(status="PASS", tests="PASS")
        client=Local([
            plan("work",items=[dict(name="loading",kind="analysis",title="Compute load")]),
            plan("python",save_as="loading",spec=dict(code="x=3",tests="assert True")),
            plan("python",save_as="loading",spec=dict(code="x=3",checks=[dict(var="x",min=0,max=4)])),
            plan("memo",action="list"),
            plan("memo",action="search",query="loading"),
            dict(action="hold",reason="inspected")])
        with TemporaryDirectory() as d:
            project=Path(d)/"src"
            project.mkdir()
            (project/"brief.txt").write_text("Check a load.")
            with EngineeringSession(project,Path(d)/"work",gateway=client,remote=remote) as session:
                session.solve("Calculate load")
        frames=client.frames
        self.assertGreater(memo(frames[1])["auto_memory"]["notes"],0)
        self.assertEqual(last(frames[2])["status"],"NEEDS_REPAIR")
        self.assertEqual(last(frames[3])["verification"],"checked")
        self.assertNotIn("checks",captured[-1])
        self.assertIn("assert",captured[-1]["tests"])
        self.assertIn("automatic",last(frames[4]))
        self.assertGreater(memo(frames[-1])["auto_memory"]["reused"],0)
        automated=last(frames[4])["automatic"]
        self.assertFalse(any(r["kind"]=="risk" and r["status"]=="open" for r in automated))
        self.assertTrue(any(r["kind"]=="requirement" and r["status"]=="resolved" for r in automated))

    def test_real_calculation_and_source_replacement(self):
        from tests.test_engineering_runtime import ControlTests, work, finish
        fixture=ControlTests("test_end_to_end")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        session=fixture.start([work(),fixture.calc,finish])
        result=session.solve("Calculate DC power and check current.\nAssumption: Steady operation.")
        self.assertEqual(result["status"],"DONE")
        self.assertIn("288.0 W",str(session.wm.list(status="verified")))
        self.assertIn("Steady operation.",str(session.wm.list(kind="assumption",status="open")))
        fixture.file.write_text("Supply is now 12 V.")
        session.project.scan()
        self.assertEqual(session.book.state()["open"],3)
        self.assertNotIn("288.0 W",str(session.wm.list(status="verified")))
