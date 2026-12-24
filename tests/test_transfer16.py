from hashlib import sha256
import asyncio
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from smater_rplm import transfer
from smater_rplm.ple_transport import ProtocolError


class Fake:
    """Test-only virtual roots for the fixed trusted inventory program."""
    limits = {"max_output_bytes":256, "exec_timeout_sec":20}

    def __init__(self,root):
        self.root = root
        self.read_sizes = []

    async def exec(self,cmd,timeout_sec):
        result = await asyncio.to_thread(subprocess.run,['/bin/bash','-c',cmd],
                                         timeout=timeout_sec,capture_output=True,text=True)
        return dict(exit_code=result.returncode,truncated=False,timed_out=False,
                    output=result.stdout or result.stderr)

    async def read_file(self,path):
        payload = (self.root/path.lstrip('/') if not path.startswith('/tmp/') else Path(path)).read_bytes()
        self.read_sizes.append(len(payload))
        if len(payload)>10000000:
            raise AssertionError("oversized RPC")
        return payload


def record(path,body):
    return dict(path=path,sha256=sha256(body).hexdigest(),size=len(body))


class Transfers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.fs = self.root/'filesystem'
        self.fs.mkdir()
        self.local = self.root/'mirror'
        self.client = Fake(self.root)
        self.patch = patch.object(transfer,'_REMOTE',
            transfer._REMOTE.replace("BASE = ''", "BASE = "+repr(str(self.root))))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def test_large_unicode_exact_and_empty(self):
        path = "plan'; $cost ø.dxf"
        body = b'xyz'*3400000
        (self.fs/path).write_bytes(body)
        (self.fs/'empty').touch()
        files = await transfer.mirror(self.client,self.local)
        self.assertEqual(files['/filesystem/'+path],sha256(body).hexdigest())
        self.assertEqual((self.local/'filesystem'/path).read_bytes(),body)
        self.assertEqual((self.local/'filesystem/empty').read_bytes(),b'')
        self.assertGreaterEqual(len(self.client.read_sizes),3)

    async def test_alternate_input_root_is_deduplicated(self):
        (self.fs/'fixture').write_text('source')
        (self.root/'app').mkdir()
        (self.root/'app/files').symlink_to(self.fs)
        files = await transfer.mirror(self.client, self.local)
        self.assertEqual(list(files), ['/filesystem/fixture'])

    async def test_root_cannot_leave_input_trees(self):
        (self.root/'app').mkdir()
        (self.root/'app/files').symlink_to(self.root)
        with self.assertRaises(transfer.ProtocolError):
            await transfer.mirror(self.client, self.local)

    async def test_link_refused(self):
        (self.fs/'fixture').write_text("real")
        (self.fs/'copy').symlink_to(self.fs/'fixture')
        with self.assertRaises(ProtocolError):
            await transfer.mirror(self.client,self.local)
        self.assertFalse(self.local.exists())

    async def test_hardlink_refused(self):
        (self.root/'other').write_text("real")
        os.link(self.root/'other',self.fs/'copy')
        with self.assertRaises(ProtocolError):
            await transfer.mirror(self.client,self.local)

    async def test_growth_during_chunk_transfer(self):
        source=self.fs/'drawing'
        source.write_bytes(b'b'*10000001)
        read=self.client.read_file
        async def change(path):
            data=await read(path)
            if len(data)==8*1024**2:
                with source.open('ab') as stream:
                    stream.write(b'extra')
            return data
        self.client.read_file=change
        with self.assertRaises(ProtocolError):
            await transfer.mirror(self.client,self.local)
        self.assertFalse(self.local.exists())

    async def test_corrupt_read(self):
        (self.fs/'source').write_bytes(b'X')
        original = self.client.read_file
        async def corrupt(path):
            return b'Y' if path=='/filesystem/source' else await original(path)
        self.client.read_file=corrupt
        with self.assertRaises(ProtocolError):
            await transfer.mirror(self.client,self.local)
        self.assertFalse(self.local.exists())

    async def test_immutable_and_outputs(self):
        (self.fs/'source').write_bytes(b'X')
        sources=await transfer.mirror(self.client,self.local)
        dst=self.fs/'output'
        dst.mkdir()
        result=dst/'report.csv'
        result.write_bytes(b'abc')
        manifest=[record('/filesystem/output/report.csv',b'abc')]
        await transfer.verify_outputs(self.client,manifest,sources)
        for candidate in [[], manifest*2, [record('/filesystem/../bad',b'abc')],
                          [record('/filesystem/output/report.csv',b'wrong')]]:
            with self.assertRaises(ProtocolError):
                await transfer.verify_outputs(self.client,candidate,sources)
        (dst/'stray').touch()
        with self.assertRaises(ProtocolError):
            await transfer.verify_outputs(self.client,manifest,sources)
        (dst/'stray').unlink()
        (self.fs/'source').write_bytes(b'Y')
        with self.assertRaises(ProtocolError):
            await transfer.verify_outputs(self.client,manifest,sources)
        manifest.append(record('/filesystem/source',b'Y'))
        with self.assertRaises(ProtocolError):
            await transfer.verify_outputs(self.client,manifest,sources)
        await transfer.verify_outputs(self.client,manifest,sources,writable=['/filesystem/source'])

    async def test_timeout(self):
        async def timeout(cmd,timeout_sec):
            return dict(exit_code=124,timed_out=True,truncated=False,output='')
        self.client.exec=timeout
        with self.assertRaises(ProtocolError):
            await transfer.mirror(self.client,self.local)

    async def test_explicit_app_files_and_empty_project(self):
        (self.root/'app/output').mkdir(parents=True)
        (self.root/'app/secret').write_bytes(b"never read")
        allowed=['/app/report.md','/app/output/results.json']
        sources=await transfer.mirror(self.client,self.local,allowed_paths=allowed)
        self.assertEqual(sources,{})
        self.assertTrue(self.local.is_dir())
        artifacts=[]
        for name in allowed:
            (self.root/name[1:]).write_bytes(b'result')
            artifacts.append(record(name,b'result'))
        with self.assertRaises(ProtocolError):
            await transfer.verify_outputs(self.client,artifacts,sources)
        await transfer.verify_outputs(self.client,artifacts,sources,allowed_paths=allowed)
        files=await transfer.mirror(self.client,self.root/'second',allowed_paths=allowed)
        self.assertEqual(set(files),set(allowed))
        public=await transfer.mirror(self.client,self.root/'third')
        self.assertEqual(public,{})
        (self.root/'app/output/stray').touch()
        with self.assertRaises(ProtocolError):
            await transfer.verify_outputs(self.client,artifacts,sources,allowed_paths=allowed)
