"""Contract, artifact and held-register regression cases. No benchmark data."""
import csv
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from smater_ops.obligations import contracts
from smater_ops.review_recovery import reopen
from smater_rplm.v2_checks import inspect_room


class Scope(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manual = self.root/"design_conditions.md"
        self.spec = self.root/"range.md"
        self.spec.write_text("3.1 Pressure shall be at least 30 kPa.")
        self.other = self.root/"other.md"
        self.other.write_text("2.1 Oil temperature shall be below 65 K.")
        self.manual.write_text(
            "# Design Conditions\n### 2.4 'register.csv'\nOne row per clause in section\n7.2, naming the document used.\n"
            "## 7.2 Obligations\n2 clauses, 1 hard.\n"
            "| id | class | requirement | source |\n|---|---|---|---|\n"
            "| **F-07** | HARD | Pressure shall be at least 30 kPa. | range.md. |\n"
            "| **F-07a** | soft | Explain the protection method. | This manual. |\n"
            "## 8. Notes\nService oil shall be 65 K.\n")
        self.question = "Submit register.csv -- every requirement in the design conditions, document, clause, value."
        self.rows = [["range.md","F-07","30 kPa"],["design_conditions.md","F-07a","Sealed"]]
        self.bound = dict(name="pressure",kind="min",min=30,unit="kPa",path=str(self.manual),
                          quote="Pressure shall be at least 30 kPa.",anchor="line 9",ref="source")
    def check(self):
        path = self.root/"register.csv"
        with path.open("w") as stream:
            w=csv.writer(stream)
            w.writerow(["document","clause","value","how_satisfied"])
            w.writerows(self.rows)
        spec=contracts(dict(items={"pressure": self.bound}),self.question,[path.name])
        return inspect_room(path,[self.spec,self.manual,self.other],contract=spec[path.name])
    def test_exact_scope_and_separate_authority(self):
        r=self.check()
        self.assertTrue(r["ok"],r["errors"])
        self.assertEqual(r["trace"]["assurance"]["covered"],2)
        self.assertGreater(r["trace"]["assurance"]["review"],0)
    def test_no_missing_optional_priority_row(self):
        self.rows.pop()
        self.assertIn("F-07a",str(self.check()["errors"]))
    def test_duplicate_and_extra_are_not_coverage(self):
        self.rows.append(self.rows[-1])
        self.assertFalse(self.check()["ok"])
        self.rows[-1]=["range.md","F-08","30 kPa"]
        self.assertFalse(self.check()["ok"])
    def test_existing_but_wrong_source(self):
        self.rows[0][0]="other.md"
        self.assertFalse(self.check()["ok"])
    def test_no_value_by_substring_or_unknown_identifier(self):
        for val in ["30 MPa","30.1 kPa","130 kPa","TBD"]:
            self.rows[0][-1]=val
            self.assertFalse(self.check()["ok"])
    def test_no_silent_shrinking_of_malformed_table(self):
        self.manual.write_text(self.manual.read_text().replace("2 clauses","3 clauses"))
        self.assertFalse(self.check()["ok"])
    def test_broad_contract_stays_broad(self):
        self.question="Submit register.csv with document, clause, value for all sources"
        self.assertIn("other.md",str(self.check()["errors"]))
    def test_explicit_bound_still_required(self):
        self.bound.update(path=str(self.other),unit="K",min=65,quote="Oil temperature shall be below 65 K.")
        self.assertFalse(self.check()["ok"])
    def test_competing_value_beats_correct_sentence(self):
        self.rows[0]=["range.md","F-07","25 kPa","Use 30 kPa"]
        self.assertFalse(self.check()["ok"])
    def test_repeated_rule_pinned_by_source_line(self):
        self.manual.write_text(self.manual.read_text().replace("# Design Conditions",
            "# Design Conditions\nFinal minimum is 30 kPa.").replace("Pressure shall be at least 30 kPa.","Final minimum is 30 kPa."))
        self.bound.update(anchor="line 10",quote="Final minimum is 30 kPa.",kind="rule")
        self.assertFalse(self.check()["ok"])
        self.rows[0].append(self.bound["quote"])
        self.assertTrue(self.check()["ok"])
    def test_wrong_section_is_not_silently_accepted(self):
        self.manual.write_text(self.manual.read_text().replace("## 7.2 Obligations","## 7.21 Obligations"))
        self.assertFalse(self.check()["ok"])
    def test_explanation_not_a_blank_value_escape(self):
        self.rows[0]=["range.md","F-07","TBD","30 kPa"]
        self.assertFalse(self.check()["ok"])
    def test_duplicate_authority_is_not_resolved_by_first_match(self):
        from smater_rplm.register_scope import resolve
        with self.assertRaises(ValueError):
            resolve(dict(enumeration="Design Conditions",file="register.csv"),
                    {str(self.manual):[],str(self.root/"v1/design_conditions.md"):[]})
    def test_bare_id_is_not_coverage_for_another_clause(self):
        self.rows[0][1],self.rows[1][1]="F-07a","F-07"
        self.assertFalse(self.check()["ok"])


class Held(unittest.TestCase):
    def setUp(self):
        db=self.db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE jobs(id TEXT,task,status,result,reason,ticket);
            CREATE TABLE waits(parent,child);
            CREATE TABLE budget_units(unit,spent,held,cap);
            INSERT INTO budget_units VALUES('calls',7,0,28);
            INSERT INTO waits VALUES('root','reply');
        """)
        reason="Blocked on trace. ZIP sha256 "+"f"*64
        self.last=dict(event="decision",turn=7,role="root",job="root",answer=dict(action="hold",reason=reason))
        root=json.dumps(dict(op="reason",inputs=dict(question="goal")))
        db.execute("insert into jobs values('root',?,'BLOCKED',NULL,?,NULL)",(root,reason))
        result=dict(tool="feedback",status="NEEDS_REPAIR",reason="Rebuild the actual register with the current bounds in a tested artifact cell. No matching automated trace receipt.")
        db.execute("insert into jobs values('reply',?,'DONE',?,NULL,NULL)",(json.dumps(dict(op="tool",inputs=dict(op="feedback"))),json.dumps(result)))
    def test_consumed_hold_returns_no_verified_receipt(self):
        self.assertEqual(reopen(self.db,"goal",7,self.last),[])
        self.assertEqual(self.db.execute("select status from jobs where id='root'").fetchone()[0],"READY")
        self.assertEqual(self.db.execute("select spent from budget_units").fetchone()[0],7)
    def test_unrelated_hold_is_not_eligible(self):
        self.db.execute("update jobs set result='{}' where id='reply'")
        with self.assertRaises(ValueError):reopen(self.db,"goal",7,self.last)
    def test_hold_must_match_snapshot(self):
        self.last["answer"]["reason"]="Different "+'d'*64
        with self.assertRaises(ValueError):reopen(self.db,"goal",7,self.last)
    def test_cannot_resume_different_root(self):
        self.last["job"]="other"
        with self.assertRaises(ValueError):reopen(self.db,"goal",7,self.last)
    def test_no_replay_or_new_budget(self):
        for sql in ["update jobs set ticket=1 where id='root'", "update budget_units set cap=7"]:
            self.db.execute("savepoint test")
            self.db.execute(sql)
            with self.assertRaises(ValueError):reopen(self.db,"goal",7,self.last)
            self.db.execute("rollback to test")
