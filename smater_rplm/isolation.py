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
from pathlib import Path, PurePosixPath
import re
import shlex

from .ple_transport import Cancelled, ProtocolError

GUIDE = ("Remote Python spec {code,tests?,artifacts?:[absolute remote filenames],"
         "timeout?:1..120 seconds}. Each call is fresh inside the task. Read /filesystem, "
         "use OUT (list of pathlib.Paths) to write requested files in order. Create parents. "
         "Use the requested destination. New PLE files may use /filesystem/, "
         "/app/files/ or /app/output/. Only edit explicitly issued output templates. "
         "Use assert statements in tests, executed after code with shared variables. "
         "On failure inspect output and correct code. Files may persist after failure. "
         "A PASS is execution feedback only.")
_WORKER = Path(__file__).with_name('_isolate_worker.py').read_text(encoding='utf8')


def _prepare(spec, allowed_paths, client, review=None):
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
    timeout = spec.get('timeout',45)
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError('Expected timeout in 1..120s')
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
    payload = json.dumps(request,ensure_ascii=False,separators=(',',':')).encode()
    if len(payload)>85000:
        raise ValueError('Cell exceeds 85 KB. Split into smaller operations.')
    # Only base64 plus constant supervisor source reaches the shell. Keep below
    # Linux's 128 KiB per-argument limit even when the task path contains quotes.
    command = ('cd / && exec /usr/bin/env -i PATH="$PATH" python3 -I -B -c '+
               shlex.quote(_WORKER)+' '+base64.b64encode(payload).decode())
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
    request,command = _prepare(spec,allowed_paths,client,review)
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

    def __call__(self, spec):
        return self._submit(spec,None)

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
            return future.result(timeout=135)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise
