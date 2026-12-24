from hashlib import sha256
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from smater_rplm import artifact_checks as checks
from smater_rplm.ple_transport import ProtocolError


def archive(items):
    out = io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name, payload in items:
            z.writestr(name,payload)
    return out.getvalue()


class Task:
    async def exec(self, command, timeout_sec):
        assert command.startswith('python3 -I ')
        r = subprocess.run(['/bin/sh','-c',command],text=True,capture_output=True,
                           timeout=timeout_sec)
        return dict(exit_code=r.returncode, truncated=False, timed_out=False,
                    output=r.stdout+r.stderr)


class ArtifactChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'filesystem').mkdir()
        stub = checks._REMOTE.replace("BASE = ''",f"BASE = {str(self.root)!r}")
        p = patch.object(checks,'_REMOTE',stub)
        p.start()
        self.addCleanup(p.stop)

    def record(self, name, data):
        path = '/filesystem/'+name
        (self.root/path[1:]).write_bytes(data)
        return dict(path=path, size=len(data), sha256=sha256(data).hexdigest())

    async def test_zip_office_roundtrip(self):
        from openpyxl import Workbook
        from docx import Document
        book, doc = Workbook(), Document()
        book.active['A1']='test'
        doc.add_paragraph('report')
        x,d = io.BytesIO(),io.BytesIO()
        book.save(x)
        doc.save(d)
        payload = archive([('book.xlsx',x.getvalue()),('report.docx',d.getvalue()),
                           ('dir/test.csv',b'id,qty\na,2'),('values.json',b'{"value":4}')])
        item = self.record("test' $HOME.zip",payload)
        receipts = await checks.check_files(Task(), [item])
        self.assertEqual(receipts[0]['status'],'PASS')
        self.assertEqual(receipts[0]['sha256'],item['sha256'])
        self.assertGreaterEqual(receipts[0]['members'],4)

    async def test_no_execution_or_link_following(self):
        item = self.record('solution.py',b'raise SystemExit(1)')
        await checks.check_files(Task(),[item])
        link = self.root/'filesystem/link.py'
        link.symlink_to('solution.py')
        for docs in ([],[item,item],[dict(item,path='/filesystem/link.py')],
                     [dict(item,path='/filesystem/not_here.py')],[dict(item,size=42)],
                     [dict(item,sha256='0'*64)],[dict(item,path='/etc/passwd')]):
            with self.assertRaises(ProtocolError):
                await checks.check_files(Task(),docs)

    async def test_reject_unsafe_or_corrupt(self):
        link = zipfile.ZipInfo('linked.txt')
        link.external_attr = 0o120777 << 16
        for name,data in [('bad.xlsx', archive([('xl/workbook.xml',b'<workbook/>')])),
                          ('bad.pdf',b'123'),('bad.zip',b'bad'),
                          ('a.zip',archive([('../x.txt',b'1')])),
                          ('a.zip',archive([(link,b'other.txt')])),
                          ('a.zip',archive([('x.csv',b'a,b\n1')])),
                          ('a.zip',archive([('x.zip',archive([('payload.exe',b'MZ')]))])),
                          ('a.zip',archive([('x.txt',b'a'),('X.txt',b'b')])),
                          ('a.zip',archive([('x.txt',b'aaaa')]).replace(b'aaaa',b'bbbb')),
                          ('bad.json',b'{"a":1,"a":2}'),('bad.py',b'print('),
                          ('bad.ifc',b'TODO'),('bad.dxf',b'EOF'),('bad.txt',b'  ')]:
            with self.subTest(name=name), self.assertRaises(ProtocolError):
                await checks.check_files(Task(),[self.record(name,data)])

    async def test_bad_transport(self):
        class Failed:
            async def exec(self,command,timeout_sec):
                return dict(exit_code=0,output='{}',truncated=True,timed_out=False)
        with self.assertRaises(ProtocolError):
            await checks.check_files(Failed(),[self.record('ok.txt',b'done')])

    async def test_archive_collisions_and_hidden_content(self):
        for payload in (archive([('a.txt',b'a'),('a.txt/b.txt',b'b')]),
                        archive([('a.txt/b.txt',b'b'),('a.txt',b'a')]),
                        archive([('outer.zip',archive([('ok.md',b'report')]))])+b'junk',
                        archive([('in.csv',b'\xff\xff')])):
            with self.assertRaises(ProtocolError):
                await checks.check_files(Task(),[self.record('bad.zip',payload)])

    async def test_batch_formats(self):
        files = [('model.dxf',b'  0\r\nSECTION\r\n  2\r\nENTITIES\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n'),
                 ('model.ifc',b"ISO-10303-21;HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;DATA;ENDSEC;END-ISO-10303-21;"),
                 ('data.tsv',b'a\tb\n1\t2'),('notes.txt',b'content')]
        receipts = await checks.check_files(Task(),[self.record(*f) for f in files])
        self.assertEqual([r['format'] for r in receipts],['dxf','ifc','tsv','txt'])
