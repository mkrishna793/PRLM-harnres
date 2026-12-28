"""Cross-branch checkpoint and memory lifecycle regressions."""
import json
import tempfile
import unittest

from smater_ops.auto_memory import observe_batch, summary
from smater_ops.working_memory import WorkingMemory
from smater_rplm.db import Database, canonical


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(temp.name)
        self.wm = WorkingMemory(self.db)

    def test_scope_isolation_and_provenance(self):
        self.wm.set('pressure','requirement','12 kPa',refs=['doc:1'],observed=['doc:1'])
        self.wm.set('pressure','requirement','17 kPa',scope='cooling',refs=['doc:2'],observed=['doc:2'])
        self.wm.batch([dict(key='pressure',kind='requirement',value='19 kPa',refs=['doc:2'])],
                      scope='cooling',observed=['doc:2'])
        other = WorkingMemory(self.db)
        self.assertEqual(other.search('pressure')['matches'],2)
        self.assertEqual({(n['key'],n['scope'],n['value']) for n in other.list()['notes']},
                         {('pressure','cooling','19 kPa'), ('pressure','root','12 kPa')})
        digest = other.digest()
        self.assertEqual(digest['total'],2)
        self.assertEqual({(n['scope'],n['refs'][0]) for n in digest['open_reqs']},
                         {('root','doc:1'),('cooling','doc:2')})
        self.assertIn('cooling',other.review_summary())
        with self.assertRaises(ValueError):
            self.wm.batch([dict(key='pressure',kind='risk',scope='root',value='bad')], scope='cooling')

    def test_no_partial_values_or_silent_lost_keys(self):
        note = '界'*200 + ' 100.025 psi'
        self.wm.set('head','requirement',note,refs=['r'])
        d = self.wm.digest()
        self.assertIn('head',str(d))
        self.assertNotIn('界',str(d))
        self.assertLessEqual(len(canonical(d).encode()),420)
        self.assertNotIn('界',self.wm.review_summary())
        self.assertEqual(self.wm.search('head')['notes'][0]['value'],note)
        for n in (0,1,10,64,120,500):
            buf=self.wm.digest(n)
            self.assertTrue(buf is None or len(canonical(buf).encode())<=n)

    def test_open_risk_survives_branch_join(self):
        self.wm.set('hot', 'risk', 'Check 50 K limit', scope='heat', refs=['sensor:1'])
        risk = self.wm.digest()['open'][0]
        self.assertEqual(risk, dict(key='hot', scope='heat', kind='risk',
                                    value='Check 50 K limit', refs=['sensor:1']))

    def test_migrate_legacy_database(self):
        with self.db.tx() as c:
            c.execute("DROP TABLE wm_notes")
            c.execute("CREATE TABLE wm_notes(key TEXT PRIMARY KEY,kind TEXT,scope TEXT,value TEXT,refs TEXT,status TEXT,updated_ns INTEGER)")
            c.execute("INSERT INTO wm_notes VALUES('q','risk','root','legacy','[]','open',1)")
        wm = WorkingMemory(self.db)
        wm.set('q','risk','second',scope='child')
        self.assertEqual([r['value'] for r in wm.list()['notes']],['second','legacy'])

    def test_batch_idempotent_bounded_receipts(self):
        self.assertFalse(observe_batch(self.wm,[]))
        self.assertFalse(observe_batch(self.wm,[{'id':'a','op':'tool','result':{'tool':'read'}}]))
        self.assertEqual(summary(self.wm),{})
        rows = [dict(id='job_1',op='tool',result={'tool':'python','status':'PASS','output':'must not leak'}),
                dict(id='job_2',op='tool',result={'tool':'python','status':'FAIL','error':'secret'}),
                dict(id='branch_1',op='reason',result={'answer':'secret','status':'PASS'})]
        self.assertTrue(observe_batch(self.wm,rows,scope='motor'))
        self.assertFalse(observe_batch(self.wm,list(reversed(rows)),scope='motor'))
        info = summary(WorkingMemory(self.db))
        self.assertEqual(info['batch']['scope'],'motor')
        self.assertEqual(info['batch']['count'],3)
        self.assertEqual(info['batch']['issues'],1)
        self.assertIn('branch_1',info['batch']['refs'])
        self.assertIn('job_2',info['batch']['refs'])
        self.assertNotIn('secret',str(info))
        self.assertNotIn('must not leak',str(info))
        self.assertLessEqual(len(json.dumps(info).encode()),400)
        self.assertEqual(self.wm.list()['total'],0)
        self.assertEqual(self.wm.search('job_2')['batches'][0]['scope'],'motor')

    def test_oversized_receipts_redacted_and_bounded(self):
        for i in range(120):
            rows = [dict(id=str(i)+'a'*58,op='reason',result={'answer':'untrusted'}),
                    dict(id=str(i)+'b'*58,op='tool',result={'status':'UNKNOWN'}),None]
            observe_batch(self.wm,rows,scope='branch_'+str(i))
        result = summary(self.wm)
        self.assertLessEqual(len(json.dumps(result).encode()),400)
        self.assertNotIn('untrusted',str(result))
        with self.db.tx() as c:
            self.assertLessEqual(c.execute('SELECT count(*) FROM wm_batches').fetchone()[0],96)
