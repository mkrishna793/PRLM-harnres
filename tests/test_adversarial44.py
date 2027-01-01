"""Black-box mutations of completed submissions. No benchmark fixtures or rubric data."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from smater_rplm import documentation as doc


class Mutations(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.primary=self.base/'issued.txt'
        self.rule=self.base/'manual.txt'
        self.limit=self.base/'limits.txt'
        self.path=self.base/'publish.zip'
        self.configure('18 kW')
        self.names=dict(register='schedule.csv',narrative='decision.md')

    def configure(self,value,complete=True):
        self.primary.write_text('2.1 Adopt '+value+' per manual.txt §3.1.')
        self.rule.write_text('3.1 Rating '+value+' per limits.txt clause 8.4.')
        self.limit.write_text('8.4 Equipment requires Class B.\n8.5 Historical Class C.')
        g=self.graph=doc.Project([self.primary,self.rule,self.limit])
        g.bind('specified',self.primary,'2.1',value,scope='unit')
        if complete:
            g.bind('design',self.rule,'3.1',value,scope='unit')
            g.bind('classification',self.limit,'8.4','Class B',scope='unit')
        g.require('Rating','specified',description='Governing service rating')

    def mutate(self,members,names):
        with zipfile.ZipFile(self.path,'w') as archive:
            for name,body in members.items():
                archive.writestr(name,body)
        verdict=self.graph.audit(self.path,**names)
        self.assertFalse(verdict['ok'],verdict)
        self.assertIsNone(verdict['sha256'])

    def test_discipline_matrix(self):
        for discipline,unit in (('civil','kPa'),('structural','kN'),('electrical','A'),('mechanical','kW')):
            value='18 '+unit
            self.configure(value)
            self.assertTrue(self.graph.compile(self.path,**self.names)['ok'])
            with zipfile.ZipFile(self.path) as archive:
                baseline={k:archive.read(k) for k in archive.namelist()}
            table=baseline['schedule.csv'].decode()
            memo=baseline['decision.md'].decode()
            tests={'unit':table.replace(value,'18 Hz'),'magnitude':table.replace(value,'19 '+unit),
                   'clause':table.replace('8.4','8.5'),'qualifier':table.replace('Class B','Class C'),
                   'wrong edition':table.replace('manual.txt','withdrawn.txt'),
                   'orphan':'\n'.join(table.splitlines()[:-1]),
                   'duplicate':table+table.splitlines()[-1]+'\n',
                   'extra column':'\n'.join(line+',rogue' for line in table.splitlines()),
                   'missing scope':table.replace('unit',''),
                   'formula':table.replace(value,'=9+9')}
            for label,change in tests.items():
                with self.subTest(discipline=discipline,mutation=label):
                    self.assertNotEqual(table,change)
                    self.mutate({**baseline,'schedule.csv':change},self.names)
            for label,change in [('datum',memo.replace('Governing service rating','')),
                                 ('citation',memo.replace('limits.txt','other.txt')),
                                 ('unsupported',memo+'\nAccepted without approval')]:
                with self.subTest(discipline=discipline,mutation=label):
                    self.assertNotEqual(memo,change)
                    self.mutate({**baseline,'decision.md':change},self.names)

    def test_source_directed_repair_and_no_progress(self):
        self.configure('18 kW',False)
        g=self.graph
        self.assertFalse(g.review()['ok'])
        def bind(trial,findings):
            for hint in findings['actions']:
                if hint['action']!='bind':continue
                name=hint['document']
                trial.bind(name,self.base/name,hint['clause'],
                           'Class B' if name=='limits.txt' else '18 kW',scope='unit')
        self.assertEqual(g.repair(lambda *_:None)['rounds'],1)
        self.assertFalse(g.repair(bind,capacity=1)['ok'])
        self.assertEqual(len(g.items),1)
        self.assertTrue(g.repair(bind)['ok'])
        self.assertTrue(g.compile(self.path,**self.names)['ok'])

    def test_bad_binding_cannot_rewrite_source(self):
        self.graph.items['specified']['row']['value']='999 kW'
        with self.assertRaises(ValueError):self.graph.compile(self.path,**self.names)

    def test_preserves_existing_on_error(self):
        self.path.write_bytes(b'previous')
        with self.assertRaises(ValueError):
            self.graph.compile(self.path,**self.names,extras={'../changed.pdf':b'x'})
        self.assertEqual(self.path.read_bytes(),b'previous')

    def test_workbook_structure(self):
        import openpyxl
        template=self.base/'template.xlsx'
        names=dict(register='schedule.xlsx',narrative='decision.md',template=template)
        w=openpyxl.Workbook()
        w.active.title='Register'
        w.active.append(list(self.graph.records()[0]))
        w.create_sheet('Instructions')['A1']='Keep the drawing number'
        w.save(template)
        w.close()
        self.assertTrue(self.graph.compile(self.path,**names)['ok'])
        with zipfile.ZipFile(self.path) as archive:
            baseline={k:archive.read(k) for k in archive.namelist()}
        for label in ('hidden extra','missing sheet','foreign formula','instructions','corrupt'):
            with self.subTest(mutation=label):
                w=openpyxl.load_workbook(io.BytesIO(baseline['schedule.xlsx']))
                if label=='hidden extra':w.create_sheet('Spare').sheet_state='hidden'
                if label=='missing sheet':del w['Instructions']
                if label=='foreign formula':w['Register']['M5']='=2+3'
                if label=='instructions':w['Instructions']['A1']='Altered instructions'
                stream=io.BytesIO()
                w.save(stream)
                w.close()
                self.mutate({**baseline,'schedule.xlsx':b'bad' if label=='corrupt' else stream.getvalue()},names)

    def test_docx_unchecked_story(self):
        from docx import Document
        names=dict(register='index.tsv',narrative='basis.docx')
        self.assertTrue(self.graph.compile(self.path,**names)['ok'])
        with zipfile.ZipFile(self.path) as archive:
            baseline={k:archive.read(k) for k in archive.namelist()}
        w=Document(io.BytesIO(baseline['basis.docx']))
        w.sections[0].header.paragraphs[0].text='Superseded - do not issue'
        stream=io.BytesIO()
        w.save(stream)
        self.mutate({**baseline,'basis.docx':stream.getvalue()},names)


    def test_worker_compiles_with_an_offline_sdk(self):
        from smater_rplm import _isolate_worker as worker, sdk
        from tests.test_rlb42 import circuit
        code="""
from smater import documentation,rlb,__version__
from pathlib import Path
p=Path("design.txt")
p.write_text("1.1 Supply 12 V.\\n1.2 Demand 2 A.\\n1.3 Duration 2 s.")
g=documentation.Project([p])
g.bind('v',p,'1.1','12 V',scope='circuit')
g.bind('i',p,'1.2','2 A',scope='circuit')
g.bind('s',p,'1.3','2 s',scope='circuit')
g.study(rlb.solve(%r),{'power[0].v':'v','power[0].i':'i','energy[0].time_s':'s'})
r=g.compile('package.zip',register='checks.csv',narrative='note.md',schedule='numbers.csv')
""" % circuit()
        result=worker.run(dict(code=code,tests="assert __version__=='5.2.0' and r['ok'] and g.explain('energy[0]')['value']==48",
                               artifacts=[],timeout=20,sdk_v2=sdk.bundle()),str(self.base))
        self.assertEqual(result['status'],'PASS',str(result)[:450])
        self.assertEqual(result['tests'],'PASS')

    def test_source_ambiguity_requires_unambiguous_choice(self):
        self.limit.write_text('8.4 Class B was observed.\n8.5 Class C was observed.\n9.5 Limits selection supersedes limits alternative.')
        g=doc.Project([self.limit])
        for key,loc,v in [('before','8.4','Class B'),('after','8.5','Class C')]:
            g.bind(key,self.limit,loc,v,role='equipment',scope='issue')
        g.bind('revision',self.limit,'9.5','Limits selection supersedes limits alternative',scope='revision')
        with self.assertRaises(ValueError):
            g.prefer('selected','after',['before'],directive='revision',reason='Chosen alternative')

    def test_long_graph_requires_review_at_explicit_cutoff(self):
        from smater_rplm import assurance32,authority44
        self.primary.write_text('\n'.join(f'{i}.1 Adopt 18 kW per clause {i+1}.1.' for i in range(1,21))+
                                '\n21.1 Rated 18 kW.')
        book=assurance32.inventory([self.primary])
        rows=[dict(path=str(self.primary),clause=f'{i}.1',value='18 kW') for i in range(1,22)]
        bounds=[dict(path=str(self.primary),clause='1.1')]
        for key in ('max_nodes','max_depth'):
            self.assertFalse(authority44.audit(book,rows,bounds,**{key:4})['complete'])
        self.assertTrue(authority44.audit(book,rows,bounds,max_depth=24)['complete'])


    def test_long_filename_is_not_an_unrelated_short_title(self):
        from smater_rplm import authority44 as refs
        paths=['/r/Design Basis.pdf','/r/Basis.pdf','/r/2024 power guidelines.pdf']
        names=refs._authority_names(paths,None)
        for text,n in [('Adopt 10 kW per Design Basis.pdf §4.2.',0),
                       ('Apply §4.2 of Design Basis.pdf.',0),
                       ('Apply section 2.1 of 2024 power guidelines.pdf for load.',2),
                       ('Apply §4.2 of Basis.pdf.',1)]:
            with self.subTest(text=text):
                found=list(refs._references(text,names,'self'))
                self.assertEqual(found[0][0],paths[n])
                self.assertFalse(found[0][3])

    def test_qualifier_polarity(self):
        from smater_rplm.authority44 import support
        for negative in ('Not Class B','Class B is prohibited','Do not use Class B','Class B shall not be used'):
            with self.subTest(negative=negative):
                self.assertTrue(support(negative,['Class B']))
                self.assertTrue(support('Use Class B',[negative]))
                self.assertFalse(support(negative,[negative]))
        self.assertFalse(support('Use Class B',['Class B']))
        self.assertTrue(support('Class B is required',['Class B','Class B is prohibited']))

    def test_reversed_numeric_threshold(self):
        from smater_rplm.authority44 import support
        self.assertTrue(support('Limit to a maximum of 12 V',['minimum 12 V']))
        self.assertTrue(support('Minimum 25 kPa',['<= 25 kPa']))
        self.assertFalse(support('At least 25 kPa',['>= 25000 Pa']))
        self.assertFalse(support('Allowable maximum 25 kPa',['25 kPa']))
