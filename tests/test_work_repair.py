import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smater_rplm.autonomous import delivery_job
from smater_rplm.runtime import Frame
from smater_ops.controller import EngineeringSession
from smater_ops import plan_review
from smater_ops.vision_turn import VisionTurn

def trade(name="cost",kind="pump"):
    return dict(op="trade",name=name,kind=kind,options=[{"bad":"literal"}],objectives={"power":"min"})

def change(**kw):
    return dict(dict(op="work",action="rescope",name="cost",kind="analysis",
                     reason="Coupled objective needs a multi-physics calculation"), **kw)

def pipeline(*steps,**kw):
    return dict(op="pipeline",steps=list(steps),**kw)

class WorkRepair(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src=Path(tmp.name)/"inputs"
        self.src.mkdir()
        self.ws=Path(tmp.name)/"ws"
        self.s=self.open_session()
        self.book=self.s.book
        plan_review.initialize(self.s.rt.db)
        self.book.add([dict(name="cost",kind="trade",kernel="pump"),
                       dict(name="upstream",kind="source"), dict(name="summary",kind="analysis",needs=["cost"])])
        self.s._indexed=True

    def open_session(self):
        gateway=SimpleNamespace(prompt="",model="local",rates=(0,0),url=SimpleNamespace(hostname="localhost"))
        session=EngineeringSession(self.src,self.ws,gateway=gateway)
        self.addCleanup(session.__exit__,None,None,None)
        return session

    def call(self,job):
        return self.s.tool(Frame(inputs=job,evidence={},children=[],answer=None))

    def test_reserve_inspects_pipeline(self):
        self.assertTrue(delivery_job(pipeline(dict(op="bind",items=[]),trade())))
        self.assertTrue(delivery_job(dict(op="python",spec={"recheck":True,"tests":"assert a"})))
        self.assertFalse(delivery_job(pipeline(dict(op="search"),trade())))
        self.assertFalse(delivery_job(pipeline(dict(op="facts",fallback=dict(op="search")),trade())))
        self.assertFalse(delivery_job(pipeline()))
        self.assertFalse(delivery_job(pipeline(trade(),on_error="continue")))

    def test_two_strikes_survive_restart(self):
        with patch("smater_ops.controller.run_recipe",side_effect=ValueError("expected units compatible with W")) as solve:
            self.assertEqual(self.call(trade())["strikes"],1)
            self.assertEqual(self.call(trade())["strikes"],2)
            self.s=self.open_session()
            self.assertEqual(self.call(trade())["status"],"BLOCKED")
            self.assertEqual(solve.call_count,2)
            self.call(trade("another"))
            self.assertEqual(solve.call_count,3)

    def test_rescope_preserves_dag_and_invalidates_receipts(self):
        self.book.attempt("summary","PASS")
        before=plan_review.snapshot(self.s.rt.db)["revision"]
        self.assertEqual(self.call(change(add_needs=["upstream"]))["status"],"RESCOPED")
        with self.s.rt.db.tx() as db:
            self.assertEqual(db.execute("select count(*) from book_attempt").fetchone()[0],0)
            self.assertEqual(set(map(tuple,db.execute("select * from book_need"))),
                             {("cost","upstream"),("summary","cost")})
        self.assertNotEqual(before,plan_review.snapshot(self.s.rt.db)["revision"])
        self.assertEqual(self.book.state()["open"],3)

    def test_cannot_downgrade(self):
        for proposal in (change(kind="group"),change(name="upstream"),change(reason=""),
                         change(add_needs=["summary"]),change(_scope="child"),change(target="other")):
            self.assertEqual(self.call(proposal)["status"],"FAIL")
        self.assertEqual(self.book.state()["open"],3)

    def test_reapproval_is_mandatory(self):
        self.s.require_plan_review=True
        self.s.wm.set("task_goal","decision","Select least cost design.")
        self.s.wm.set("base","requirement","Use verified loads.",refs=["src-1"])
        rev=plan_review.snapshot(self.s.rt.db)["revision"]
        plan_review.approve(self.s.rt.db,rev)
        self.assertEqual(self.call(change())["status"],"RESCOPED")
        self.assertFalse(plan_review.snapshot(self.s.rt.db)["approved"])
        self.assertFalse(self.s.wm.list(status="verified")["notes"])
        with self.assertRaises(ValueError):
            plan_review.approve(self.s.rt.db,rev)

    def test_comparison_at_python_boundary(self):
        self.assertEqual(self.call(change())["status"],"RESCOPED")
        payload=dict(objective="cost",unit="USD",direction="min",selected="B",
                     options=[["A",10,True],["B",12,True]])
        job=dict(op="python",save_as="cost",spec=dict(code="total=10",tests="assert total == 10"))
        self.s.remote=lambda spec:dict(status="PASS",tests="PASS",artifacts=[],
            output="SMATER_COMPARE "+json.dumps(payload))
        self.assertEqual(self.call(job)["status"],"NEEDS_REPAIR")
        self.assertEqual(self.book.state()["open"],3)
        payload["selected"]="A"
        result=self.call(job)
        self.assertEqual(result["status"],"PASS",result)
        self.assertEqual(result["comparison"]["best"],10)
        self.assertEqual(self.book.state()["open"],2)

    def test_dont_convert_invalid_comparison(self):
        from smater_ops.work_repair import check_comparison
        for rows in ([["a",0,True]], [["a",1,True],["a",2,True]], [["a",1,False],["b",2,True]],
                     [["a",float("nan"),True],["b",2,True]],[["a",1,1],["b",2,True]]):
            obj=dict(objective="power",unit="W",direction="min",selected="a",options=rows)
            with self.assertRaises(ValueError):
                check_comparison("SMATER_COMPARE "+json.dumps(obj))

    def test_pipeline_and_direct_share_breaker(self):
        with patch("smater_ops.controller.run_recipe",side_effect=ValueError("Wrong unit")) as solve:
            self.assertEqual(self.call(pipeline(trade()))["status"],"HALTED")
            self.assertEqual(self.call(trade())["strikes"],2)
            self.assertEqual(self.call(pipeline(trade()))["status"],"HALTED")
            self.assertEqual(solve.call_count,2)
            release=dict(op="work",action="retry",name="cost",reason="Convert pressure to kPa first")
            self.assertEqual(self.call(release)["status"],"RETRY_ALLOWED")
            self.assertEqual(self.call(trade())["strikes"],1)

    def test_real_engineering_failures_are_not_bad_input(self):
        with patch("smater_ops.controller.run_recipe",return_value=dict(status="INFEASIBLE")):
            for _ in range(3):
                self.assertEqual(self.call(trade())["status"],"INFEASIBLE")

    def test_different_domains_no_fixed_recipe(self):
        for kernel in ("dc","beam","runoff","heat","pump"):
            ret=self.call(change(kind="trade",kernel=kernel))
            self.assertEqual(ret["status"],"RESCOPED",ret)
            self.assertEqual(self.call(trade(kind="other"))["strikes"],1)
        self.assertEqual(self.book.revision(),5)

    def test_mcp_preflight_blocks_same_target_not_correction(self):
        view=VisionTurn.__new__(VisionTurn)
        view.views=view.children=[]
        view.contract=view.is_child=view.review=False
        view.tripped={"cost"}
        for job in [trade(),pipeline(trade())]:
            with self.assertRaisesRegex(ValueError,"Two input mismatches"):
                view._plan(dict(action="plan",jobs=[job]))
        self.assertEqual(view._plan(dict(action="plan",jobs=[change()]))[0]["jobs"],[change()])

    def test_bad_kernel_reopens_stale_success(self):
        self.book.attempt("summary","PASS")
        self.assertEqual(self.call(trade(name="summary"))["strikes"],1)
        with self.s.rt.db.tx() as db:
            self.assertFalse(db.execute("SELECT 1 FROM book_attempt WHERE name='summary' AND status='PASS'").fetchone())

    def test_delivery_pipeline_crosses_real_eight_call_reserve(self):
        self.s._active_job=self.s._job="root"
        self.s._visible=set()
        cap=dict(max_steps=180,steps_free=8,jobs_free=10,fanout_free=8,fanout_used=12,
                 max_fanout=20,jobs_used=12,max_jobs=22)
        frame=lambda job:Frame(inputs={"question":"choose design"},children=[],evidence={
            "inventory":{"value":{"files":1}}},answer={"action":"plan","jobs":[job]})
        budget=dict(limits=dict(calls=180),spent=dict(calls=172),outstanding=dict(calls=0))
        with patch.object(self.s.rt.scheduler,"capacity",return_value=cap), \
             patch.object(self.s.rt.budget,"status",return_value=budget):
            from smater_rplm.autonomous import AutonomousSession
            def dispatch(job):
                return AutonomousSession._route(self.s,frame(job)).children[0].inputs
            self.assertEqual(dispatch(pipeline(trade()))["op"],"pipeline")
            self.assertIn("Verification reserve",dispatch(dict(op="search",query="foo"))["reason"])


    def test_pipeline_preserves_large_trade_result_before_display_compaction(self):
        large={"status":"FEASIBLE","frontier":["x"*4200]}
        with patch("smater_ops.controller.run_recipe",return_value=large):
            step=dict(trade(),expect={"non_empty":"frontier"})
            self.assertEqual(self.call(pipeline(step))["status"],"PASS")

    def test_cannot_release_with_success_instead_of_an_audit(self):
        self.assertEqual(self.call(change())["status"],"RESCOPED")
        self.assertEqual(self.call(change(kind="trade",kernel="beam"))["status"],"RESCOPED")
        self.assertEqual(self.call(change(kind="calc",kernel="dc"))["status"],"FAIL")
        self.assertEqual(self.book.revision(),2)
