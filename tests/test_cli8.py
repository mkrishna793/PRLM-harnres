import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from smater_rplm.__main__ import main
from smater_rplm.ple_server import _export
from smater_rplm.ple_transport import ProtocolError


def invoke(*args):
    stream=io.StringIO()
    with patch("sys.argv",["smater",*map(str,args)]),contextlib.redirect_stdout(stream):
        code=main()
    return code,json.loads(stream.getvalue())


class CLITests(unittest.TestCase):
    def test_source_history(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/"files"
            root.mkdir()
            work=Path(temp)/"work"
            (root/"source.txt").write_bytes(b"prior revision")
            invoke("ask",root,"find source","--workspace",work)
            (root/"source.txt").write_bytes(b"new revision")
            invoke("ask",root,"find source","--workspace",work)
            query=["history",root,"source.txt","--workspace",work]
            code,out=invoke(*query)
            self.assertEqual(len(out["versions"]),2)
            old=out["versions"][1]["digest"]
            copy=Path(temp)/"old.txt"
            code,out=invoke(*query,"--digest",old,"--out",copy)
            self.assertEqual(code,0)
            self.assertEqual(copy.read_bytes(),b"prior revision")

    def test_engines(self):
        code,result=invoke('engines')
        self.assertEqual(code,0)
        self.assertIn('pyspice',result)
        for backend,model in [('openmdao','electrothermal'),('calculix','thermal_bar'),
                              ('pyspice','rc_ac'),('xyce','divider_dc')]:
            code,spec=invoke('simulate',backend,'--template','--model',model)
            self.assertEqual(spec['model'],model)

    def test_assure(self):
        code,spec=invoke('assure','civil','--template')
        self.assertEqual(spec['domain'],'civil')
        code,out=invoke('assure','civil','--example')
        self.assertEqual((code,out['status']),(0,'PASS'))

    def test_bounded_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'files'
            root.mkdir()
            (root/'spec').write_text('test')
            _,event=invoke('ask',root,'size beam','--workspace',Path(temp)/'private',
                           '--require','structural','--context-bytes',18000)
            self.assertIn('assure',event['instructions'])
            self.assertEqual(event['context']['frame']['inputs']['required_domains'],['structural'])


class ExportTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_verified_set(self):
        class Remote:
            files={}
            async def exec(self,command):
                return dict(output="1",truncated=False,timed_out=False,exit_code=0)
            async def write_file(self,target,data):
                self.files[target]=data
            async def read_file(self,target):
                return self.files[target]
        c=Remote()
        path='/filesystem/output/t.csv'
        instruction='save to '+path
        for bad in ({},{path:'other.csv'},{path:'t.csv',path+'2':'t.csv'}):
            with self.assertRaises(ProtocolError):
                await _export(c,None,bad,instruction,set(),approved={'t.csv':b'abc'})
        self.assertFalse(c.files)
        await _export(c,None,{path:'t.csv'},instruction,set(),approved={'t.csv':b'abc'})
        self.assertEqual(c.files,{path:b'abc'})
