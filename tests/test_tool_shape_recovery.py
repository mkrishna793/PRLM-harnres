import json
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
import pymupdf
from smater_ops.vision_turn import VisionTurn
from smater_rplm.engineering_tools import _execute
from smater_ops.controller import EngineeringSession
from tests.test_wave5_memory_pipeline import Local


class Shapes(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base=Path(d.name)
        self.root=self.base/'sources'
        self.root.mkdir()
        with pymupdf.open() as doc:
            sheet=doc.new_page()
            sheet.insert_text((55,55),'Width shall be 24 m')
            doc.save(self.root/'sheet.pdf')
        self.s=SimpleNamespace(graph=None,project=SimpleNamespace(root=self.root))

    def test_ocr_does_not_guess_a_box_or_claim_success(self):
        res=_execute(self.s,'spatial',dict(path='sheet.pdf',page=1,ocr=True))
        self.assertEqual(res['status'],'REVIEW')
        self.assertFalse(res['ocr_performed'])
        self.assertIn('bbox',res['hint'])
        self.assertIn('crops',res)

    def test_flat_and_nested_arguments_match_and_ambiguous_ones_fail(self):
        loc=dict(path='sheet.pdf',page=1,query='Width')
        self.assertEqual(_execute(self.s,'spatial',loc),_execute(self.s,'spatial',{'spec':loc}))
        with self.assertRaises(ValueError):
            _execute(self.s,'spatial',dict(spec=loc,page=2))

    def test_source_map_path_is_exact_and_does_not_open_paths(self):
        (self.root/'other.txt').write_text("Other")
        s=EngineeringSession(self.root,self.base/'cache',gateway=Local([]))
        self.addCleanup(s.__exit__,None,None,None)
        s.project.scan()
        self.assertEqual(s.graph.source_map(path='sheet.pdf')['count'],1)
        self.assertEqual(s.graph.source_map()['count'],2)
        with self.assertRaises(ValueError):
            s.graph.source_map(path='../other.txt')

    def test_child_warning_uses_real_budget(self):
        (self.base/'dispatch.json').write_text(json.dumps({'model_label':'antigravity'}))
        v=VisionTurn(self.base,dict(id='id',context={'frame':{'inputs':{'subtask':True}}}))
        v.budget={'steps_used':5,'calls_left':78}
        info=v.packet({})['smater']
        self.assertEqual(info['child_soft_cap'],6)
        self.assertIn('cited',info['budget_warning'])
