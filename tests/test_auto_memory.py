"""Automatic engineering notebook tests using only isolated synthetic data."""
import json
import tempfile
import unittest

from smater_ops.auto_memory import observe, summary
from smater_ops.working_memory import WorkingMemory
from smater_rplm.db import Database


class AutomaticMemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.wm = WorkingMemory(Database(temp.name))

    def test_scoped_requirements_are_bounded_and_do_not_overwrite_manual_notes(self):
        self.assertEqual(summary(self.wm), {})
        self.wm.set("motor", "decision", "manual note")
        args = {"items": [{"name": "motor", "kind": "calc", "title": "Do not copy source prose"}]}
        for _ in range(3):
            observe(self.wm, "work", args, {"total": 1})
        observe(self.wm, "work", args, {"total": 1}, scope="branch")
        self.assertEqual(summary(self.wm)["notes"], 2)
        page = self.wm.search("motor")
        self.assertEqual(len(page["automatic"]), 2)
        self.assertNotIn("source prose", str(page))
        self.assertEqual(page["notes"][0]["value"], "manual note")
        self.assertEqual(summary(self.wm)["reused"], 0)
        other = WorkingMemory(self.wm.db)
        other.search("motor")
        stats = summary(other)
        self.assertEqual(stats["reads"], 2)
        self.assertEqual(stats["hits"], 2)
        self.assertEqual(stats["reused"], 2)
        self.assertEqual(stats["avoided"], 0)
        self.assertLessEqual(len(json.dumps(stats, ensure_ascii=False).encode()), 400)

    def test_graph_result_has_units_and_replaced_evidence_is_not_returned(self):
        self.wm.db.initialize("CREATE TABLE eng_nodes(id INTEGER PRIMARY KEY,name TEXT,kind TEXT,state TEXT,ref TEXT,payload TEXT)")
        values = {"P": [3.5, "kW"]}
        with self.wm.db.tx() as c:
            c.execute("INSERT INTO eng_nodes VALUES(1,'motor','result','ACTIVE',NULL,?)",
                      (json.dumps({"result":{"response": {"status": "PASS", "values": values}}}),))
        observe(self.wm, "calc", {}, {"node": 1, "name":"motor", "status":"PASS", "refs":["e1"], "values":values})
        note = self.wm.search("motor")["automatic"][0]
        self.assertIn("3.5 kW", note["value"])
        self.assertEqual(note["node"], 1)
        self.assertEqual(note["status"], "verified")
        with self.wm.db.tx() as c:
            c.execute("UPDATE eng_nodes SET state='STALE'")
        self.assertFalse(self.wm.search("motor").get("automatic"))
        self.assertNotIn("3.5 kW", str(summary(self.wm)))

    def test_pass_does_not_certify_python_or_leak_arbitrary_code_and_output(self):
        observe(self.wm, "python", {"spec":{"tests":"assert True"}}, {"status":"PASS","output":"private"})
        self.assertEqual(summary(self.wm), {})
        observe(self.wm, "python", {"save_as":"stress"}, {"status":"PASS","tests":"PASS","output":"private"})
        note = self.wm.search("stress")["automatic"][0]
        self.assertEqual(note["status"], "open")
        observe(self.wm, "python", {}, {"status":"FAIL", "error":"private"})
        self.assertEqual(self.wm.list(kind="risk")["automatic"][0]["kind"], "risk")
        self.assertNotIn("private", str(self.wm.list()))
        self.assertNotIn("private", str(summary(self.wm)))

    def test_retention_fails_closed_on_malformed_inputs(self):
        for i in range(120):
            observe(self.wm, "work", {"items":[{"kind":"source","name":f"req_{i}"}]}, {"total":i+1})
        self.assertLessEqual(summary(self.wm)["notes"], 96)
        self.assertLessEqual(len(json.dumps(summary(self.wm)).encode()), 400)
        observe(self.wm,"work",{"items":[None]}, {})
        observe(self.wm,"python",{},None)
        self.assertEqual(summary(None), {})
        self.assertFalse(self.wm.search("missing").get("automatic"))

    def test_summary_counts_observed_reuse_and_bounds_notes(self):
        self.wm.db.initialize("""
          CREATE TABLE jobs(id INTEGER PRIMARY KEY,status TEXT,task TEXT);
          CREATE TABLE live_waits(parent INTEGER,child INTEGER);
          CREATE TABLE eng_edges(source INTEGER, dependent INTEGER);
          CREATE TABLE eng_nodes(id INTEGER PRIMARY KEY,state TEXT,kind TEXT);
          INSERT INTO jobs VALUES(1,'DONE','{"op":"tool"}'),(2,'RUNNING','{"op":"tool"}');
          INSERT INTO live_waits VALUES(3,1),(4,1),(3,2),(4,2);
          INSERT INTO eng_nodes VALUES(1,'ACTIVE','source'), (2,'ACTIVE','result'),
            (3,'ACTIVE','result'), (4,'STALE','result');
          INSERT INTO eng_edges VALUES(1,2),(1,3),(1,4);
        """)
        self.wm.set("unconfirmed", "assumption", "Need wind case confirmation")
        self.wm.list()
        out = summary(self.wm)
        self.assertEqual(out["avoided"], 1)
        self.assertEqual(out["evidence_reused"], 1)
        self.assertEqual(out["manual"], 1)
        self.assertEqual(out["open_assumptions"], 1)
        self.assertEqual(out["hits"], 1)
        self.assertIn("[assumption:open]", self.wm.review_summary())

    def test_non_active_source_and_scope_safety(self):
        self.wm.db.initialize("""
            CREATE TABLE eng_nodes(id INTEGER PRIMARY KEY,name TEXT,kind TEXT,state TEXT,ref TEXT,payload TEXT);
            INSERT INTO eng_nodes VALUES (1,'bus','source','ACTIVE','ref','{"value":24,"unit":"volt","quote":"secret raw data"}');
        """)
        observe(self.wm,"bind",{},{"nodes":[1],"status":"RECORDED"})
        self.assertIn("24 volt",str(summary(self.wm)))
        self.assertNotIn("secret raw data",str(self.wm.search("bus")))
        with self.wm.db.tx() as c:
            c.execute("UPDATE eng_nodes SET state='CONFLICT'")
        self.assertFalse(self.wm.search("bus").get("automatic"))
