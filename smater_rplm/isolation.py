"""Autonomous Python for PLE. No host-side execution or transparent retries.

The evaluator's disposable task container is the isolation boundary. The model's
program has ordinary task permissions. The path policy scopes artifact reporting,
not arbitrary writes. Re-read each output and check it independently at release.
"""
import asyncio
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import secrets
import zlib

from .ple_transport import Cancelled, ProtocolError

GUIDE = ("Remote Python spec {code,tests?,artifacts?:[absolute remote filenames],"
         "timeout?:1..120 seconds}. Each call is fresh inside the task. Read /filesystem, "
         "use OUT (list of pathlib.Paths) to write requested files in order. Create parents. "
         "Use the requested destination. New PLE files may use /filesystem/, "
         "/app/files/ or /app/output/ only where collected. Only edit explicitly issued output templates. "
         "Use assert statements in tests, executed after code with shared variables. "
         "On failure inspect output and correct code. Files may persist after failure. "
         "A PASS is execution feedback only.")
_WORKER = Path(__file__).with_name('_isolate_worker.py').read_text(encoding='utf8')


def _max_timeout():
    raw = os.environ.get('SMATER_MAX_CELL_TIMEOUT', '120')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 120
    return max(120, min(300, value))


def _prepare(spec, allowed_paths, client, review=None, *, uploads=None, reports=None):
    if type(spec) is not dict or spec.keys()-{'code','tests','timeout','artifacts'}:
        raise ValueError("Invalid cell specification")
    code, tests = spec.get('code'),spec.get('tests','')
    paths = spec.get('artifacts',[])
    if review is not None:
        if paths or not tests or not isinstance(review,list) or not review:
            raise ValueError("Review requires tests and an existing artifact manifest only")
        paths=[]
        for item in review:
            if (not isinstance(item,dict) or type(item.get('size'))!=int
                or not 0<item['size']<=128*1024**2
                or not isinstance(item.get('sha256'),str)
                or not re.fullmatch('[0-9a-f]{64}',item['sha256'])):
                raise ValueError("Invalid review manifest")
            paths.append(item.get('path'))
    max_timeout = _max_timeout()
    timeout = spec.get('timeout',45)
    if type(timeout) is not int or not 1 <= timeout <= max_timeout:
        raise ValueError(f'Expected timeout in 1..{max_timeout}s')
    if not isinstance(code,str) or not code.strip() or not isinstance(tests,str):
        raise ValueError('Supply code and optional tests as Python text')
    if tests and not tests.strip():
        raise ValueError('Empty tests')
    if type(paths) is not list or len(paths)>32:
        raise ValueError('Provide up to 32 artifact paths')
    allowed = frozenset(allowed_paths)
    for name in paths:
        if not isinstance(name,str) or not name.isprintable() or len(name)>1024 or '\\' in name:
            raise ValueError('Invalid artifact path')
        path = PurePosixPath(name)
        public = name.startswith('/filesystem/') and (
            name in allowed or 'output' in path.parts[2:-1])
        app = name in allowed and name.startswith('/app/') and (
            len(path.parts)==3 or name.startswith(('/app/output/','/app/files/')))
        if (not (public or app) or str(path)!=name or '..' in path.parts):
            raise ValueError('Disallowed artifact path: '+name)
    if len(set(paths))!=len(paths):
        raise ValueError("Duplicate artifact path")
    available = client.limits.get('exec_timeout_sec',600) - 4
    if available<1:
        raise ValueError('Task time limit is too short to run the cell')
    request = dict(code=code,tests=tests,artifacts=paths,timeout=min(timeout,available))
    if review is not None:
        request['review']=[dict(path=p,size=item['size'],sha256=item['sha256'])
                           for p,item in zip(paths,review)]
        request['artifacts']=[]
    if reports:
        request["report_archive"]=reports
    if re.search(r"\bsmater(?:\b(?!-)|_io\b|_eng\b|_docs\b|_reports\b)",code+"\n"+tests):
        from .sdk import bundle
        request["sdk_v2"]=bundle(evidence=bool(re.search(r"\b(evidence43|coverage43|authority44|documentation|rlb)\b",code+"\n"+tests)),extended=bool(re.search(r"\b(rlb|documentation|studio|closure|explore|closure40|explore40)\b",code+"\n"+tests)))
    payload = json.dumps(request,ensure_ascii=False,separators=(',',':')).encode()
    if len(payload)>2*1024*1024:
        raise ValueError("Cell exceeds 2 MiB. Use document(build) or divide it into stages.")
    # Preserve the original JSON wire form for small cells and virtual clients.
    # The trusted SDK can exceed this budget by itself. Keep the old untrusted
    # request ceiling on clients that have no file transfer capability.
    if len(payload)-len(request.get('sdk_v2',''))>85000 and not callable(getattr(client,'write_file',None)):
        raise ValueError("Client lacks large-cell transport. Use document(build) or smaller cells.")
    # The worker accepts zlib, including on execution-only clients. Decide whether
    # file transport is necessary from the actual encoded command length below.
    packed=payload if len(payload)<=85000 else zlib.compress(payload,3)
    prefix='cd / && exec /usr/bin/env -i PATH="$PATH" python3 -I -B -c '+shlex.quote(_WORKER)+' '
    arg=base64.b64encode(packed).decode()
    if len(prefix.encode())+len(arg)>120000:
        # Compress only the trusted worker, retaining the literal JSON request on small transports.
        worker=base64.b64encode(zlib.compress(_WORKER.encode(),9)).decode()
        loader="import base64,zlib;exec(compile(zlib.decompress(base64.b64decode("+repr(worker)+")),'<smater-worker>','exec'))"
        prefix='cd / && exec /usr/bin/env -i PATH="$PATH" python3 -I -B -c '+shlex.quote(loader)+' '
    if len(prefix.encode())+len(arg)>120000:
        if not callable(getattr(client,"write_file",None)):
            raise ValueError("Large cell requires task file transport. Use document(build).")
        path="/tmp/smater-cell-"+secrets.token_hex(16)
        if uploads is not None:
            uploads.append((path,packed))
        arg="@"+path+":"+hashlib.sha256(packed).hexdigest()
    command=prefix+arg
    return request,command


def _decode(response,request):
    review=request.get('review')
    def fail(reason):
        return dict(status='FAIL',tests='NOT_RUN',exit_code=response.get('exit_code'),
                    **({'readback':[]} if review else {}),
                    timed_out=bool(response.get('timed_out')),truncated=bool(response.get('truncated')),
                    output=reason+'\n'+str(response.get('output',''))[-1200:],artifacts=[])
    if (response.get("exit_code") != 0 or response.get('timed_out') is not False
            or response.get('truncated') is not False):
        return fail('Task execution interrupted or truncated. Inspect task files before retrying.')
    try:
        data = json.loads(response['output'])
        if review:
            hashes=data.pop('readback')
            expected=[item['sha256'] for item in review] if data['status']=='PASS' else []
            if hashes!=expected:
                raise ValueError
        if (set(data)!={'status','tests','exit_code','output','truncated','timed_out','artifacts'}
            or type(data['exit_code']) is not int or type(data['output']) is not str
            or type(data['timed_out']) is not bool or type(data['truncated']) is not bool
            or data['tests'] not in ('PASS','FAIL','SKIPPED','NOT_RUN')
            or data['status'] not in ('PASS','FAIL') or type(data['artifacts']) is not list):
            raise ValueError
        if data['status']=='PASS':
            if (data['exit_code'] or data['timed_out']
                or data['tests']!=('PASS' if request['tests'] else 'SKIPPED')
                or [a['path'] for a in data['artifacts']]!=request['artifacts']):
                raise ValueError
            for item in data['artifacts']:
                if (set(item)!={'path','size','sha256'} or type(item['size']) is not int
                    or not 0<item['size']<=128*1024**2
                    or not re.fullmatch('[0-9a-f]{64}',item['sha256'])):
                    raise ValueError
        elif data['artifacts']:
            raise ValueError
        if review:
            data['readback']=hashes
        return data
    except (ValueError,TypeError,KeyError,RecursionError,AttributeError):
        return fail('Malformed task worker response')


async def execute(client, spec, *, allowed_paths=()):
    """Execute exactly once. Caller supplies its task's connected PLEClient."""
    return await _execute(client,spec,allowed_paths,None)


async def _execute(client,spec,allowed_paths,review):
    uploads=[]
    request,command = _prepare(spec,allowed_paths,client,review,uploads=uploads)
    text=request['code']+'\n'+request['tests']
    if (re.search(r"\breportlab\b|\brpl\s*\.\s*publish\b|\b(?:docs|reports|smater_docs|smater_reports)\s*\.\s*build\b|\bfrom\s+smater\.(?:docs|reports)\s+import",text)
            and callable(getattr(client,"write_file",None))):
        from .report_runtime import install
        archive=await install(client)
        uploads=[]
        request,command=_prepare(spec,allowed_paths,client,review,uploads=uploads,reports=archive)
    for path,packed in uploads:
        if await client.write_file(path,packed)!=len(packed):
            raise ValueError("Cell transfer incomplete, code did not run")
    deadline = request['timeout']+4
    try:
        response = await asyncio.wait_for(client.exec(command,timeout_sec=deadline),deadline+6)
    except Cancelled:
        raise
    except asyncio.TimeoutError as exc:
        # No further RPC is safe on a websocket with a lost request id.
        raise ProtocolError("Lost cell response. Abort task without retrying.") from exc
    report = _decode(response,request)
    report['code_sha256'] = hashlib.sha256(request['code'].encode()).hexdigest()
    report['tests_sha256'] = hashlib.sha256(request['tests'].encode()).hexdigest()
    return report


class RemoteKernel:
    """Sync adapter for a Session worker thread. Keep the client's loop running."""
    def __init__(self, client, loop, *, allowed_paths=(), products=None):
        self.client,self.loop,self.allowed_paths = client,loop,tuple(allowed_paths)
        self.products=products
        self._stats = {"cells": 0, "passes": 0, "failures": 0, "timeouts": 0, "reviews": 0}

    def stats(self):
        """Return lightweight execution telemetry for this remote kernel."""
        return dict(self._stats)

    def document_bytes(self,item):
        """Read only manifest-bound files, with a size and SHA check at the caller."""
        if not 0<item["size"]<=128<<20:raise ValueError("invalid document size")
        async def fetch():
            limit=min(7_000_000,self.client.limits.get("max_read_bytes",7_000_000))
            if item["size"]<=limit:
                return await self.client.read_file(item["path"])
            # A single file can exceed the RPC frame limit. Keep each reply bounded.
            out=bytearray()
            width=min(384000,self.client.limits.get("max_output_bytes",65536)*3//5)
            if width<512:raise ValueError("insufficient document readback limit")
            for start in range(0,item["size"],width):
                code=("import base64; f=open("+repr(item["path"])+",'rb'); "
                      f"f.seek({start}); print(base64.b64encode(f.read({width})).decode())")
                reply=await self.client.exec("python3 -IB -c "+shlex.quote(code),timeout_sec=30)
                if reply.get("exit_code")!=0 or reply.get("truncated"):
                    raise ValueError("incomplete document readback")
                out.extend(base64.b64decode(reply["output"].strip(),validate=True))
            return bytes(out)
        future=asyncio.run_coroutine_threadsafe(fetch(),self.loop)
        try:data=future.result(timeout=180)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise ProtocolError("lost document readback") from None
        if len(data)!=item["size"]:raise ValueError("changed document length")
        return data

    def _stage_documents(self,spec,token,blobs):
        # Preflight the final allowed output paths before sending bounded data cells.
        paths=spec.get("artifacts",[])
        allowed=self.products.allow(paths) if self.products else self.allowed_paths
        _prepare(spec,allowed,self.client)
        for i,data in enumerate(blobs):
            for start in range(0,len(data),36000):
                part=base64.b64encode(data[start:start+36000]).decode()
                init=("stage.mkdir(mode=0o700,exist_ok=True)\n" if start==0 else "")
                code=("import base64,os\nfrom pathlib import Path\n"
                      f"stage=Path('/tmp/smater-doc-{token}')\n"+init+
                      "assert not stage.is_symlink()\n"
                      f"p=stage/{str(i)!r}\nassert not p.is_symlink()\n"
                      f"with p.open({'ab' if start else 'wb'!r}) as fp:fp.write(base64.b64decode({part!r}))")
                part_result=self._submit(dict(code=code,tests=f"assert p.stat().st_size=={min(len(data),start+36000)}"),None)
                if part_result.get("tests")!="PASS":
                    raise ValueError("failed to stage document bytes")

    def __call__(self, spec):
        entry=getattr(self,"document_payloads",{}).pop(hashlib.sha256(spec.get("code","").encode()).hexdigest(),None)
        if entry:self._stage_documents(spec,*entry)
        result=self._submit(spec,None)
        files=result.get("artifacts")
        if files and result.get("status")=="PASS" and getattr(self,"triage",None) is not None:
            sources=["/"+r["path"] for r in self.triage.rows if r["path"].startswith(("filesystem/","app/files/"))]
            # Verify the immutable manifest again in a different, read-only task call.
            code=("from smater import verify\nimport json\n"
                  "for path in OUT:\n    path.read_bytes()\n"
                  f"inputs={sources!r}\n"
                  f"rules={getattr(self.triage,'delivery_rules',{})!r}\n"
                  "assert all(sum(p.name==name for p in OUT)==1 for name in rules), 'missing or ambiguous declared evidence output'\n"
                  "reports=[verify.inspect_room(p,inputs,contract=rules.get(p.name)) for p in OUT if p.name in rules or p.suffix.lower() in "
                  "('.json','.md','.zip','.xlsx','.xlsm','.csv','.tsv')]\n"
                  "for r in reports:\n"
                  "    if 'trace' in r:\n"
                  "        r['trace'].pop('locations',None)\n"
                  "        r['trace']['missing']=r['trace']['missing'][:6]\n"
                  "def compact(r):\n"
                  "    tr=r.get('trace',{})\n"
                  "    return dict(ok=r['ok'],errors=r['errors'][:4],trace={k:tr[k] for k in ('assurance','coverage43','authority44','mutations') if k in tr})\n"
                  "res=[compact(r) for r in sorted(reports,key=lambda r:(r['ok'],'trace' not in r)) if 'trace' in r or not r['ok']]\n"
                  "print(json.dumps(res or [compact(r) for r in reports[:2]],separators=(',',':')))")
            if not getattr(self.triage,'delivery_rules',{}):
                code=("from smater import verify\nimport json\nfor p in OUT:p.read_bytes()\n"
                      f"inputs={sources!r}\n"
                      "reports=[verify.inspect_room(p,inputs) for p in OUT if p.suffix.lower() in "
                      "('.json','.md','.zip','.xlsx','.xlsm','.csv','.tsv')]\n"
                      "print(json.dumps(reports)[:3000])")
            checked=self._submit(dict(code=code,tests="assert all(r['ok'] for r in reports), reports",timeout=90),files)
            ok=(checked.get("status")=="PASS" and checked.get("tests")=="PASS" and
                checked.get("readback")==[a["sha256"] for a in files])
            result["sanity"]={"passed":ok,"details":checked.get("output","")[:1200]}
            if ok and getattr(self.triage,'delivery_rules',{}):
                result["sanity"]["register_checked"]=True
                if any(rule.get("register") for rule in self.triage.delivery_rules.values()):
                    # The readback verifies selected predicates only. Make unscanned
                    # sources and uncertain clauses visible to the next model turn.
                    try:
                        reports=json.loads(checked.get('output',''))
                        checks=[r.get('trace',{}).get("assurance") for r in reports if 'trace' in r]
                    except (TypeError,ValueError,AttributeError):
                        checks=[]
                    if any(rule.get("register",{}).get("coverage43") for rule in self.triage.delivery_rules.values()):
                        coverage=[r['trace']['coverage43'] for r in reports if r.get("trace",{}).get("coverage43")] if checks else []
                        ok=bool(coverage) and all(x.get("complete") for x in coverage)
                        result['sanity']['coverage43']=coverage
                        result['sanity']['register_checked']=ok
                    expected=sum(bool(r.get('register',{}).get('authority44')) for r in self.triage.delivery_rules.values())
                    if expected:
                        records=[r["trace"]["authority44"] for r in reports if r.get("trace",{}).get("authority44")] if checks else []
                        ok=ok and len(records)==expected and all(r.get('complete') and r.get('digest') for r in records)
                        result['sanity']['authority44']=records
                        result['sanity']['register_checked']=ok
                    result['sanity']['evidence_status']=('checked' if checks and all(
                        x and x.get("verified") for x in checks) else "review_required")
            result["sanity"]["passed"]=ok
            if not ok:
                result.update(status="FAIL",tests="FAIL",artifacts=[],
                   output="Artifact sanity gate failed: "+checked.get("output","")[:1500])
        return result

    def review(self,spec,artifacts):
        """Check ordinary Python reads in the review cell. This is not attestation.

        Use OUT paths and read_bytes/read_text or explicit file.read() calls.
        Subprocesses, native decoders and mmap require an explicit read too.
        """
        if not artifacts:
            raise ValueError("No artifacts to review")
        return self._submit(spec,artifacts)

    def _submit(self,spec,review):
        try:
            this_loop = asyncio.get_running_loop()
        except RuntimeError:
            this_loop = None
        if this_loop is self.loop or not self.loop.is_running():
            raise RuntimeError("RemoteKernel needs a running client loop on another thread")
        allowed=self.allowed_paths
        if self.products:
            paths=[f['path'] for f in review] if review else spec.get('artifacts',[])
            allowed=self.products.allow(paths)
        call = _execute(self.client,spec,allowed,review)
        future = asyncio.run_coroutine_threadsafe(call,self.loop)
        try:
            result = future.result(timeout=_max_timeout() + 15)
        except concurrent.futures.TimeoutError:
            future.cancel()
            self._stats["cells"] += 1
            self._stats["timeouts"] += 1
            self._stats["failures"] += 1
            if review is not None:
                self._stats["reviews"] += 1
            raise
        self._stats["cells"] += 1
        if review is not None:
            self._stats["reviews"] += 1
        if result.get("timed_out"):
            self._stats["timeouts"] += 1
        if result.get("status") == "PASS":
            self._stats["passes"] += 1
        else:
            self._stats["failures"] += 1
        return result
