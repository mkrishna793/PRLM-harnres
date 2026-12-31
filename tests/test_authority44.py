"""Cross-source failures which a quantity-only register can miss."""
import csv
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from smater_ops.obligations import contracts
from smater_rplm import v2_checks as verify, assurance32 as assurance, sdk


class Authority(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.issue=self.root/'issue.txt'
        self.manual=self.root/'practice.txt'
        self.spec=self.root/'specification.txt'
        self.sheet=self.root/'out.zip'
        self.paths=[self.issue,self.manual,self.spec]
        self.fields=['document','clause','value','applies_to']
        self.make()

    def make(self,value='18 kW'):
        self.issue.write_text('2.1 Adopt '+value+' per practice.txt §3.1.\n9.2 Other products per missing.txt §7.5.')
        self.manual.write_text('3.1 Governing rating '+value+' per specification.txt §8.4.\n4.1 Example '+value+'.')
        self.spec.write_text('8.4 Service category Class B.\n8.5 Example Class A.')
        self.rows=[['issue.txt','2.1',value,'design rating'],['practice.txt','3.1',value,'capacity'],
                   ['specification.txt','8.4','Class B','service category']]
        self.bound=dict(path=str(self.issue),clause='2.1',name='duty',ref='r1',kind='fixed',
                        value=18,unit=value.split()[1],quote=self.issue.read_text().splitlines()[0][4:])
        self.rule=contracts(dict(ready=True,items={'duty':self.bound}),
            "Provide register.csv with document, clause, value and applies_to.",[self.sheet.name])[self.sheet.name]

    def audit(self,rows):
        out=io.StringIO()
        csv.writer(out).writerows([self.fields,*rows])
        with zipfile.ZipFile(self.sheet,'w') as z:z.writestr('register.csv',out.getvalue())
        return verify.inspect_room(self.sheet,self.paths,contract=self.rule)

    def test_orphan_upstream_is_blocking(self):
        self.assertFalse(self.audit(self.rows[:1])['ok'])
        self.assertFalse(self.audit(self.rows[:2])['ok'])
        self.assertTrue(self.audit(self.rows)['ok'])

    def test_wrong_qualitative_value_and_wrong_clause(self):
        for clause,value in [('8.5','Class A'),('8.4','Class A'),('8.4','not Class B'),('8.4','unknown')]:
            r=self.audit(self.rows[:2]+[['specification.txt',clause,value,'service category']])
            self.assertFalse(r['ok'],(clause,value))

    def test_same_value_wrong_document(self):
        decoy=self.root/'decoy.txt'
        decoy.write_text('3.1 Governing rating 18 kW.')
        self.paths.append(decoy)
        self.rows[1][0]=decoy.name
        self.assertFalse(self.audit(self.rows)['ok'])


    def test_all_domains_quantity_and_qualifier(self):
        for unit,equivalent in [('kN','18000 N'),('kPa','18000 Pa'),('A','18000 mA'),('kW','18000 W')]:
            with self.subTest(unit=unit):
                self.make('18 '+unit)
                self.rows[1][2]=equivalent
                self.assertTrue(self.audit(self.rows)['ok'])
                self.rows[1][2]='18 Hz'
                self.assertFalse(self.audit(self.rows)['ok'])
                self.rows[1][2]=equivalent
                self.rows[2][2]='Class C'
                self.assertFalse(self.audit(self.rows)['ok'])

    def test_reference_cycle_and_ambiguity(self):
        self.spec.write_text('8.4 Service category Class B per issue.txt §2.1.')
        r=self.audit(self.rows)
        self.assertTrue(r['ok'],r['errors'])
        self.assertEqual(r['trace']['authority44']['references'],3)
        folder=self.root/'other'
        folder.mkdir()
        clone=folder/'practice.txt'
        clone.write_bytes(self.manual.read_bytes())
        self.paths.append(clone)
        self.assertFalse(self.audit(self.rows)['ok'])

    def test_unknown_explicit_reference_not_same_section(self):
        self.issue.write_text('2.1 Adopt 18 kW per missing.txt §3.1.\n3.1 Similar 18 kW.')
        self.rule['register']['bounds'][0]['quote']=self.issue.read_text().splitlines()[0][4:]
        r=self.audit(self.rows+[['issue.txt','3.1','18 kW','other']])
        self.assertFalse(r['ok'])
        self.assertIn('missing authority',str(r['errors']))

    def test_unsupported_revisions(self):
        self.manual.rename(self.root/'obsolete-practice.txt')
        self.assertFalse(self.audit(self.rows)['ok'])

    def test_explicit_external_table_and_category(self):
        self.manual.write_text('3.1 Adopt 18 kW from Table B-7 of specification.txt.')
        self.spec.write_text("Table B-7 Rated values\nService shall be Class B.\nTable B-8 Other values\nService shall be Class A.")
        self.rows[-1][1]='Table B-7'
        self.assertTrue(self.audit(self.rows)['ok'])
        self.rows[-1][2]='Class A, 18 kW'
        self.assertFalse(self.audit(self.rows)['ok'])

    def test_locator_chain_and_mixed_numeric_text(self):
        self.spec.write_text("8.4 Class B for 18 kW per clause 9.3.\n9.3 Use Type Z.")
        self.rows[-1][2]='Class B, 18 kW'
        self.assertFalse(self.audit(self.rows)['ok'])
        self.rows.append(['specification.txt','9.3','Type Z','actuator'])
        self.assertTrue(self.audit(self.rows)['ok'])
        self.rows[-2][2]='Class B, 18 kW, 25 kW'
        self.assertFalse(self.audit(self.rows)['ok'])

    def test_authority_partial_and_repair(self):
        from smater_rplm import authority44 as auth
        b=assurance.inventory(self.paths)
        report=auth.audit(b,[],[self.bound])
        self.assertEqual(report['missing'],2)
        plan=auth.repairs(b,report)
        self.assertEqual(plan[0]['action'],'bind')
        self.assertIn('18 kW',plan[0]['evidence'])
        self.assertEqual(plan[1]['action'],'bind')
        self.assertIn('Class B',plan[1]['evidence'])
        self.assertIn('review',auth.brief(b,'design rating'))
        with self.assertRaises(ValueError):
            auth.repairs(assurance.inventory([self.issue]),report)
        b['partial'].append((str(self.spec),'page limit'))
        self.assertTrue(auth.audit(b,[],[self.bound])['review_required'])

    def test_must_not_accept_two_references_as_one(self):
        self.manual.write_text("3.1 Rating 18 kW per specification.txt clauses 8.4 and 8.5.")
        self.assertFalse(self.audit(self.rows)['ok'])
        self.rows.append(['specification.txt','8.5','Class A','alternate'])
        self.assertTrue(self.audit(self.rows)['ok'])

    def test_negative_and_examples_do_not_become_mandatory(self):
        self.manual.write_text('3.1 Governing rating 18 kW. Do not use specification.txt §8.4. Example per clause 97.2.')
        self.assertTrue(self.audit(self.rows[:2])['ok'])

    def test_integer_top_level_not_dimension(self):
        self.spec.write_text('Section 6 Regulatory basis\nClass B.\n18 kW output.\nSection 7 Example\nClass A.')
        self.manual.write_text('3.1 Rating 18 kW per specification.txt Section 6.')
        self.rows[-1][1]='6'
        self.assertFalse(self.audit(self.rows)['ok'])
        self.rows[-1][2]='Class B, 18 kW'
        self.assertTrue(self.audit(self.rows)['ok'])
        self.rows[-1][2]='Class A, 18 kW'
        self.assertFalse(self.audit(self.rows)['ok'])
