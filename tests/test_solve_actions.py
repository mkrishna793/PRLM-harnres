from pathlib import Path
import tempfile
import unittest
from smater_rplm.agent import Session


class ModelTools(unittest.TestCase):
    def test_ground_and_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"project"
            root.mkdir()
            (root/"design.txt").write_text("Duty 2 kg/s 4100 J/kg/K 4 K 35000 W")
            with Session(root,Path(tmp)/"run") as s:
                q="Heat rate"
                def plan(r, **job):
                    return s.solve(q, {"id":r["id"],"answer":{"action":"plan","jobs":[job]}})
                r=plan(s.solve(q), op="search",query="Duty")
                ref=r["context"]["frame"]["children"][0]["result"]["hits"][0]["ref"]
                spec={"kind":"thermal","mass_flow_kg_s":2,"specific_heat_J_kg_K":4100,
                      "temperature_difference_K":4,"capacity_W":35000}
                r=plan(r, op="solve",spec=spec, refs=[ref])
                solved=r["context"]["frame"]["children"][-1]["result"]
                self.assertEqual(solved["status"],"PASS")
                r=plan(r, op="issue",cases=[solved["case"]])
                report=r["context"]["frame"]["children"][-1]["result"]
                self.assertEqual(report["status"],"PASS")
                self.assertTrue((Path(tmp)/"run"/report["package"]/"calculations"/"report.pdf").is_file())
                self.assertEqual(plan(r,op="issue",cases=["fake"])["status"],"BLOCKED")

    def test_no_fabricated_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"data"
            root.mkdir()
            with Session(root,Path(tmp)/"work") as s:
                r=s.solve("calc")
                proposal={"action":"plan","jobs":[{"op":"solve","refs":["madeup"],"spec":{}}]}
                self.assertEqual(s.solve("calc",{"id":r["id"],"answer":proposal})["status"],"BLOCKED")

    def test_child_returns_observed_case_for_parent_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"source"
            root.mkdir()
            (root/"design.txt").write_text("Duty 2 kg/s 4100 J/kg/K 4 K 35000 W")
            with Session(root,Path(tmp)/"work") as s:
                q="assemble report"
                def plan(r, **job):
                    return s.solve(q, {"id":r["id"],"answer":{"action":"plan","jobs":[job]}})
                r=plan(s.solve(q),op="reason",question="calculate duty")
                r=plan(r,op="search",query="Duty")
                ref=r["context"]["frame"]["children"][0]["result"]["hits"][0]["ref"]
                spec={"kind":"thermal","mass_flow_kg_s":2,"specific_heat_J_kg_K":4100,
                      "temperature_difference_K":4,"capacity_W":35000}
                r=plan(r,op="solve",spec=spec,refs=[ref])
                case=r["context"]["frame"]["children"][-1]["result"]["case"]
                r=s.solve(q,{"id":r["id"],"answer":{"action":"finish","answer":"32.8 kW","refs":[ref]}})
                self.assertEqual(r["context"]["frame"]["children"][0]["result"]["cases"],[case])
                r=plan(r,op="issue",cases=[case])
                self.assertEqual(r["context"]["frame"]["children"][-1]["result"]["status"],"PASS")
