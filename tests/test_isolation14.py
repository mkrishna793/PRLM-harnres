"""Only trusted fixture cells run in the mock task. No Docker or model calls."""
import asyncio
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from smater_rplm.isolation import RemoteKernel, execute
from smater_rplm._isolate_worker import artifact,run
from smater_rplm.ple_transport import Cancelled


class Fixture:
    limits = {"exec_timeout_sec": 30}
    calls = 0

    async def exec(self, command, timeout_sec):
        self.calls += 1
        # Fixtures authored here only. Never wire this helper to a model.
        env = {"PATH": os.environ["PATH"], "NO_LEAK": "dummy", "HOME": "/tmp"}
        p = await asyncio.create_subprocess_exec(
            "/bin/bash", "-c", command, env=env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(p.communicate(), timeout_sec)
        return dict(output=out.decode(), timed_out=False,
                    exit_code=p.returncode, truncated=False)


class Isolation(unittest.IsolatedAsyncioTestCase):
    async def test_bound_review_reads_every_artifact(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            local=[]
            for i in range(2):
                f=root/str(i)
                f.write_text(f'item{i}')
                local.append(f)
            class VirtualFS(Fixture):
                async def exec(self,command,timeout_sec):
                    fixed,payload=command.rsplit(' ',1)
                    data=base64.b64decode(payload).replace(
                        b'/filesystem/project/output',str(root).encode())
                    return await super().exec(fixed+' '+base64.b64encode(data).decode(),timeout_sec)
            manifest=[dict(artifact(str(f)),path='/filesystem/project/output/'+f.name)
                      for f in local]
            remote=RemoteKernel(VirtualFS(),asyncio.get_running_loop())
            async def review(code,tests="assert True"):
                return await asyncio.to_thread(remote.review,dict(code=code,tests=tests),manifest)
            all_read="data = [p.read_text() for p in OUT]"
            expected=[m['sha256'] for m in manifest]
            ok=await review(all_read,"assert data==['item0','item1']")
            self.assertEqual((ok["status"],ok['readback']),('PASS',expected),ok)
            for code,tests in [('pass','assert True'),('OUT[0].read_bytes()','assert True'),
                               ('[p.open().close() for p in OUT]','assert True'),
                               (all_read,'assert False'),(all_read+';OUT[1].write_text("other")','assert True'),
                               (all_read,'assert True')]:
                result=await review(code,tests)
                self.assertEqual((result['status'],result['readback']),('FAIL',[]),result)
            local[1].unlink()
            other=root/'linked'
            other.write_text('item1')
            local[1].symlink_to(other)
            self.assertEqual((await review(all_read))['status'],'FAIL')
            with self.assertRaises(ValueError):
                await execute(VirtualFS(),dict(code='pass',review=manifest))

    async def test_repair_and_scoped_state(self):
        c = Fixture()
        spec = {"code":"x=2", "tests":"assert x==3, 'incorrect sum'"}
        r = await execute(c, spec)
        self.assertEqual((r['status'],r['tests']), ('FAIL','FAIL'), r)
        self.assertIn("incorrect sum", r["output"])
        spec["code"] = "x=3; print(x)"
        kernel = RemoteKernel(c,asyncio.get_running_loop())
        fixed = await asyncio.to_thread(kernel,spec)
        self.assertEqual((fixed['status'],fixed['tests']), ('PASS','PASS'), fixed)
        self.assertNotEqual(r['code_sha256'],fixed['code_sha256'])
        self.assertEqual(c.calls,2)
        self.assertEqual((await execute(c, {"code":"print(x)"}))["status"], "FAIL")

    async def test_envelope(self):
        code = """import os, resource
assert 'NO_LEAK' not in os.environ
assert resource.getrlimit(resource.RLIMIT_CPU)[0] <= 29
print("'; echo BAD; #")
print("a"*50000)
print("end-of-result")"""
        r = await execute(Fixture(), {"code":code})
        self.assertEqual(r['status'], 'PASS', r)
        self.assertEqual(r['tests'],'SKIPPED')
        self.assertTrue(r['truncated'])
        self.assertLess(len(r['output']),9500)
        self.assertIn("'; echo BAD; #",r["output"])
        self.assertIn("end-of-result",r["output"])

    async def test_reject_bad_specs_before_rpc(self):
        c = Fixture()
        for path in ["/project/output/r","/filesystem/proj/raw.s",
                     "/filesystem/../output/a","/filesystem/output/./x",
                     "/filesystem//output/a","/filesystem/output/a\n"]:
            with self.assertRaises(ValueError):
                await execute(c, {"code":"pass","artifacts":[path]})
        for spec in ({"code":"pass","timeout":True}, {"code":"pass","timeout":121},
                     {"code":"pass","env":{"X":1}},{"code":""}, {"code":"x"*300000}):
            with self.assertRaises(ValueError):
                await execute(c,spec)
        self.assertEqual(c.calls,0)

    async def test_missing_artifact(self):
        for path,allow in [("/filesystem/project/output/missing",()),
                           ("/filesystem/project/missing",["/filesystem/project/missing"])]:
            r = await execute(Fixture(), {"code":"pass","artifacts":[path]}, allowed_paths=allow)
            self.assertEqual((r['status'],r['artifacts']),('FAIL',[]))
            self.assertIn("missing",r["output"])

    async def test_explicit_app_only(self):
        for path in ('/app/missing.csv','/app/output/missing.txt'):
            spec={'code':'pass','artifacts':[path]}
            with self.assertRaises(ValueError):
                await execute(Fixture(),spec)
            report=await execute(Fixture(),spec,allowed_paths=[path])
            self.assertIn(path, report['output'])
        path='/app/private/token'
        with self.assertRaises(ValueError):
            await execute(Fixture(),{'code':'pass','artifacts':[path]},allowed_paths=[path])

    async def test_early_exit_cannot_pass(self):
        for code in ["raise SystemExit(0)","import os; os._exit(0)", "1/0"]:
            r = await execute(Fixture(), {"code":code,"tests":"assert False"})
            self.assertEqual((r['status'],r['tests']),('FAIL','NOT_RUN'),r)

    def test_fresh_artifacts_required(self):
        with TemporaryDirectory() as root:
            folder = Path(root).resolve()
            target = str(folder/'result.txt')
            spec = dict(code="OUT[0].write_text('abc')",
                        tests="assert OUT[0].stat().st_size == 3",
                        timeout=8,artifacts=[target])
            with TemporaryDirectory() as scratch:
                r = run(spec,scratch)
            self.assertEqual(r['artifacts'], [artifact(target)])
            spec["code"]="pass"
            with TemporaryDirectory() as scratch:
                r = run(spec,scratch)
            self.assertEqual(r['status'],'FAIL')
            self.assertIn('unchanged',r['output'])
            self.assertEqual(r['artifacts'],[])

    async def test_deadline(self):
        r = await execute(Fixture(), {"code":"import time;time.sleep(8)", "timeout":1})
        self.assertTrue(r['timed_out'],r)
        self.assertEqual(r['status'],'FAIL')

    async def test_wire_error_never_retried(self):
        class BadClient(Fixture):
            async def exec(self,command,timeout_sec):
                self.calls += 1
                return dict(exit_code=0,output='{"status":"PASS"}',timed_out=False,truncated=False)
        c = BadClient()
        r = await execute(c,{"code":"pass"})
        self.assertEqual((c.calls,r["status"]), (1,"FAIL"))

    async def test_sync_deadlock(self):
        loop = asyncio.get_running_loop()
        with self.assertRaises(RuntimeError):
            RemoteKernel(Fixture(),loop)({"code":"pass"})

    async def test_cancel_is_terminal(self):
        class CancelledClient(Fixture):
            async def exec(self,command,timeout_sec):
                self.calls += 1
                raise Cancelled("task ended")
        c = CancelledClient()
        with self.assertRaises(Cancelled):
            await execute(c, {"code":"pass"})
        self.assertEqual(c.calls,1)

    async def test_manifest_checked_against_declared_paths(self):
        expected = "/filesystem/custom/project (2).zip"
        received = dict(path=expected,sha256="a"*64,size=3)
        class Response(Fixture):
            clipped = False
            async def exec(self,command,timeout_sec):
                result = dict(status="PASS", tests="PASS", timed_out=False,
                              truncated=False,exit_code=0,output="",artifacts=[received])
                return dict(output=json.dumps(result), exit_code=0, timed_out=False,
                            truncated=self.clipped)
        c = Response()
        spec = dict(code="pass", tests="assert True", artifacts=[expected])
        async def check():
            return await execute(c,spec,allowed_paths=[expected])
        self.assertEqual((await check())["status"],"PASS")
        c.clipped=True
        self.assertEqual((await check())["status"],"FAIL")
        c.clipped=False
        received['path']='/filesystem/other/output/different'
        self.assertEqual((await check())["status"],"FAIL")

    def test_artifact_integrity(self):
        with TemporaryDirectory() as temp:
            p = Path(temp).resolve()/"sample"
            p.write_bytes(b"abc")
            self.assertEqual(artifact(str(p))["sha256"],
                             "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
            q = p.with_name("symlink")
            q.symlink_to(p)
            with self.assertRaises(ValueError):
                artifact(str(q))
            p.write_bytes(b"")
            with self.assertRaises(ValueError):
                artifact(str(p))
