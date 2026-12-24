"""Stdlib-only source sent to the *task*, never called by the server locally.

Resource ceilings are extra guardrails. The task container supplies the actual
security boundary. A cell has the task user's file permissions. Its tests and
output manifest are feedback, never independent proof of an engineering claim.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile


CELL = """
import json, resource, sys, os
from pathlib import Path
spec = json.load(sys.stdin)
def cap(kind, amount):
    hard = resource.getrlimit(kind)[1]
    n = min(hard,amount) if hard != resource.RLIM_INFINITY else amount
    resource.setrlimit(kind,(n,n))
cap(resource.RLIMIT_CORE,0)
cap(resource.RLIMIT_CPU,spec['timeout'])
cap(resource.RLIMIT_NOFILE,256)
cap(resource.RLIMIT_FSIZE,128*1024**2)
if sys.platform.startswith("linux"):
    cap(resource.RLIMIT_AS, 2048*1024**2)
    cap(resource.RLIMIT_NPROC,128)
namespace = {'__name__':'__main__','OUT':list(map(Path,spec['artifacts']))}
receipt = Path.cwd() / '.cell-status'
if spec.get('review'):
    # Diagnostic instrumentation only. It deliberately ignores an open
    # without a data read and cannot certify an adversarial program.
    import io,builtins
    namespace['OUT']=[Path(a['path']) for a in spec['review']]
    def key(s):
        return s.st_dev,s.st_ino
    required={key(p.lstat()):str(p) for p in namespace['OUT']}
    def monitor(method,identity):
        def read(*args,**kwargs):
            value=method(*args,**kwargs)
            if value:
                required.pop(identity,None)
            return value
        return read
    original_open=io.open
    def observing_open(*args,**kwargs):
        stream=original_open(*args,**kwargs)
        identity=key(os.fstat(stream.fileno()))
        if identity in required and stream.readable():
            for name in ('read','read1','readline','readlines','readinto','readinto1'):
                if hasattr(stream,name):
                    setattr(stream,name,monitor(getattr(stream,name),identity))
        return stream
    builtins.open=io.open=observing_open
for stage in ('code','tests'):
    if spec[stage]:
        receipt.write_text(stage)
        exec(compile(spec[stage], '<'+stage+'>', 'exec'), namespace)
if spec.get('review') and required:
    raise RuntimeError("Unread artifacts. Use Path.read_bytes() or read_text(): "+str(list(required.values())))
receipt.write_text('completed')
"""


def artifact(path):
    """Open each component without following links, including the leaf."""
    p = Path(path)
    if not p.is_absolute() or str(p)!=path or '..' in p.parts:
        raise ValueError("Invalid absolute output")
    directory = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open('/',directory)
    try:
        for name in p.parts[1:-1]:
            child = os.open(name,directory,dir_fd=parent)
            os.close(parent)
            parent = child
        info = os.stat(p.name,dir_fd=parent,follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 128*1024**2:
            raise ValueError("Output must be a nonempty regular file: "+path)
        fd = os.open(p.name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(fd,'rb') as f:
        digest = hashlib.sha256()
        for block in iter(lambda:f.read(256*1024), b''):
            digest.update(block)
        final = os.fstat(f.fileno())
        if final != info or final.st_ctime_ns != info.st_ctime_ns or f.tell()!=info.st_size:
            raise ValueError("Output changed during inspection: "+path)
    return dict(path=path,size=info.st_size,sha256=digest.hexdigest())


def revision(path):
    try:
        entry = os.lstat(path)
        return entry.st_dev,entry.st_ino,entry.st_ctime_ns,entry.st_mtime_ns,entry.st_size
    except OSError:
        return None


def run(spec, scratch):
    if not spec.get('review'):
        return run_cell(spec,scratch)
    offered=spec['review']
    failure=dict(artifacts=[],readback=[],status='FAIL',tests='NOT_RUN',
                 exit_code=1,timed_out=False,truncated=False)
    try:
        versions=[revision(item['path']) for item in offered]
        if [artifact(item['path']) for item in offered]!=offered:
            return dict(failure,output='Artifact digest or size changed before review')
        result=run_cell(spec,scratch)
        result['readback']=[]
        observed=[artifact(item['path']) for item in offered]
        if observed!=offered or versions!=[revision(item['path']) for item in offered]:
            result.update(status='FAIL',output=result['output']+'\nArtifact changed in review')
        if result['status']=='PASS':
            result['readback']=[item['sha256'] for item in observed]
        return result
    except (ValueError,OSError) as error:
        return dict(failure,output='Artifact review failed: '+str(error))


def run_cell(spec, scratch):
    before = {path:revision(path) for path in spec['artifacts']}
    env = dict(PATH=os.environ['PATH'],HOME=scratch,TMPDIR=scratch,
               OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
               NUMEXPR_NUM_THREADS='1',MPLBACKEND='Agg',LANG='C.UTF-8')
    timeout = False
    with tempfile.TemporaryFile(dir=scratch) as log:
        proc = subprocess.Popen([sys.executable,'-I','-B','-u','-c',CELL],
                                cwd=scratch,env=env,stdin=subprocess.PIPE,stdout=log,
                                stderr=subprocess.STDOUT,start_new_session=True)
        try:
            proc.communicate(json.dumps(spec).encode(),timeout=spec['timeout'])
        except subprocess.TimeoutExpired:
            timeout = True
        finally:
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=2)
            proc.stdin.close()
        length = log.seek(0,2)
        log.seek(0)
        if length>8192:
            buf = log.read(3072)+b'\n[clipped]\n'
            log.seek(-5120,2)
            buf += log.read(5120)
        else:
            buf = log.read(8192)
    try:
        # No blocking reads of a user-created pipe.
        fd = os.open(os.path.join(scratch,'.cell-status'),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            stage = os.read(fd,16)
        finally:
            os.close(fd)
    except OSError:
        stage = b''
    ok = not timeout and proc.returncode==0 and stage==b'completed'
    tests = ('SKIPPED' if not spec['tests'] else 'PASS' if ok else
             'FAIL' if stage==b'tests' else 'NOT_RUN')
    result = dict(status='PASS' if ok else 'FAIL',tests=tests,
                  exit_code=proc.returncode,timed_out=timeout,truncated=length>8192,
                  output=buf.decode('utf8','replace'),artifacts=[])
    if ok:
        try:
            for path in spec['artifacts']:
                info = artifact(path)
                if revision(path)==before[path]:
                    raise ValueError("Output unchanged since the start of this cell")
                result['artifacts'].append(info)
        except (ValueError,OSError) as error:
            result.update(status='FAIL',artifacts=[],
                          output=result['output']+'\n'+path+': '+str(error))
    return result


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='smater-',dir='/tmp') as work:
        request = json.loads(base64.b64decode(sys.argv[1]))
        print(json.dumps(run(request,work),ensure_ascii=False))
