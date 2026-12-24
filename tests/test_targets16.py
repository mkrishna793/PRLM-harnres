import unittest
from smater_rplm.targets import WorkProducts

class TargetTests(unittest.TestCase):
    def test_unique_named_templates(self):
        script='/app/files/case/output/generate.py'
        drawing='/app/files/case/submission/design.ifc'
        r=WorkProducts('Deliver the Python script at output/generate.py. Submit '+chr(96)+'submission/design.ifc'+chr(96)+'.',[script,drawing],[])
        self.assertEqual(r.writable,{script,drawing})
        self.assertIn(script,r.allow([script]))
        self.assertIn(drawing,r.allow([drawing]))

    def test_no_grant_for_references_or_ambiguity(self):
        old='/filesystem/input/output/history.pdf'
        r=WorkProducts('Use '+old+' as background.',[old],[old])
        with self.assertRaises(ValueError):r.allow([old])
        other='/filesystem/input2/output/history.pdf'
        r=WorkProducts('Submit output/history.pdf',[old,other],[])
        self.assertEqual(r.writable,set())

    def test_new_document_only_with_public_roots(self):
        r=WorkProducts('Create a report',[],[])
        for p in ('/filesystem/new.docx','/app/files/demo/output/doc.pdf','/app/output/result.csv'):
            self.assertIn(p,r.allow([p]))
        for p in ('/app/admin/test.py','/app/files/../a.py','/tmp/untrusted','/filesystem/.ssh/id'):
            with self.assertRaises(ValueError):r.allow([p])
