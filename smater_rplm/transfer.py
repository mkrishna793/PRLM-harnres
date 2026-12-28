"""Integrity-checked PLE file transfers. Inputs are private, new directories.

The task container must provide Python 3 and /tmp. File RPCs are limited to
10 MB. Larger inputs use one private 8 MiB task-side slice at a time.
"""
import asyncio
import base64
import hashlib
import json
from pathlib import PurePosixPath
import re
import shlex
import shutil

from .ple_transport import ProtocolError

_CHUNK = 8 * 1024**2
_ROOTS = ('/filesystem','/app/files')
_SHA = re.compile('[0-9a-f]{64}')

# A fixed program, never model source. Use fd walks even for ancestors of a
# listed file. Link aliases could otherwise hide a changed input or output.
_REMOTE = """
import os, stat, pathlib, sys, json, base64, tempfile, hashlib
BASE = ''
req = json.loads(base64.b64decode(sys.argv[1]))
directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def opened(name):
    fd = os.open(BASE or '/',directory)
    try:
        parts = pathlib.PurePosixPath(name).parts
        for component in parts[1:-1]:
            child = os.open(component,directory,dir_fd=fd)
            os.close(fd)
            fd = child
        return os.fdopen(os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb')
    finally:
        os.close(fd)

def signature(s):
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:
        raise ValueError('not a unique regular file')
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns

def inventory():
    rows=[]
    size=0
    def fail(exc):
        raise exc
    for root in req[1]+req[3]:
        start=BASE+root
        if not os.path.lexists(start):
            continue
        actual=os.path.realpath(start)
        if actual!=start:
            # Some worlds expose their project under both standard roots.
            # Inventory only the canonical tree, never follow arbitrary links.
            known=('/filesystem','/app/files')
            if (root in known and os.path.islink(start) and os.path.isdir(actual)
                    and any(r in req[1] and r!=root and
                            (actual==BASE+r or actual.startswith(BASE+r+'/')) for r in known)):
                continue
            raise ValueError('invalid root '+root+' resolves to '+actual)
        if root in req[3]:
            rows_to_walk=[(os.path.dirname(start),[],[os.path.basename(start)])]
        else:
            if not os.path.isdir(start):
                raise ValueError('invalid directory')
            rows_to_walk=os.walk(start,onerror=fail)
        for folder,dirs,files in rows_to_walk:
            if any(os.path.islink(os.path.join(folder,d)) for d in dirs):
                raise ValueError('linked folder')
            for leaf in files:
                path=os.path.join(folder,leaf)[len(BASE):]
                if path.startswith('/app/output/') and path not in req[4]:
                    raise ValueError('unlisted task output')
                if len(rows)>=4096 or len(path.encode())>1024:
                    raise ValueError('inventory too large')
                info=signature(os.lstat(BASE+path))
                size+=info[2]
                if size>1073741824:
                    raise ValueError('inventory exceeds 1 GiB')
                digest=hashlib.sha256()
                with opened(path) as f:
                    for block in iter(lambda:f.read(262144),b''):
                        digest.update(block)
                    if signature(os.fstat(f.fileno()))!=info or f.tell()!=info[2]:
                        raise ValueError('file changed')
                rows.append([path,info[2],digest.hexdigest()])
    return json.dumps(sorted(rows),ensure_ascii=False).encode()

def send(data):
    if req[0]=='scan' and len(data)<=req[2]:
        print(data.decode())
        return
    fd,location=tempfile.mkstemp(prefix='smater-slice-',dir='/tmp')
    with os.fdopen(fd,'wb') as out:
        out.write(data)
    print(json.dumps(dict(tmp=location,size=len(data),sha=hashlib.sha256(data).hexdigest())))

if req[0]=='scan':
    send(inventory())
elif req[0]=='part':
    with opened(req[1]) as source:
        before=signature(os.fstat(source.fileno()))
        source.seek(req[2])
        data=source.read(req[3])
        if before[2]!=req[4] or before!=signature(os.fstat(source.fileno())):
            raise ValueError("source changed while reading")
        send(data)
elif req[0]=='drop':
    os.unlink(req[1])
    print('true')
"""


def _path(raw, allowed_paths=()):
    if (not isinstance(raw,str) or not raw.isprintable() or len(raw.encode())>1024
            or '\\' in raw):
        raise ProtocolError("Unexpected project path")
    p = PurePosixPath(raw)
    app = raw in allowed_paths and raw.startswith('/app/') and (
        len(p.parts)==3 or raw.startswith('/app/output/'))
    if not app and not any(raw.startswith(r+'/') for r in _ROOTS):
        raise ProtocolError("Unapproved path")
    if str(p)!=raw or '..' in p.parts:
        raise ProtocolError("Non-canonical project path")
    return p


async def _rpc(client, *args):
    payload = base64.b64encode(json.dumps(args).encode()).decode()
    command = "cd / && python3 -I -S -B -c "+shlex.quote(_REMOTE)+" "+payload
    timeout = min(90,client.limits.get('exec_timeout_sec',90))
    result = await asyncio.wait_for(client.exec(command,timeout_sec=timeout),timeout+5)
    if result['exit_code'] or result['timed_out'] or result['truncated']:
        raise ProtocolError('Task transfer '+args[0]+' failed: '+result['output'][-260:])
    try:
        return json.loads(result['output'])
    except (ValueError,RecursionError) as exc:
        raise ProtocolError('Malformed transfer response') from exc


async def _slice(client, desc):
    tmp = desc.get('tmp') if isinstance(desc,dict) else None
    if not isinstance(tmp,str) or not re.fullmatch('/tmp/smater-slice-[a-z0-9_]{8}',tmp):
        raise ProtocolError('Unexpected remote slice')
    # Never retry transfers with an unacknowledged RPC or a lost socket.
    data = await asyncio.wait_for(client.read_file(tmp),60)
    if await _rpc(client,'drop',tmp) is not True:
        raise ProtocolError("Slice cleanup failed")
    if len(data)>_CHUNK or len(data)!=desc.get('size') or hashlib.sha256(data).hexdigest()!=desc.get('sha'):
        raise ProtocolError("Slice integrity mismatch")
    return data


async def _scan(client, allowed_paths, *, verify=False):
    limit = max(0,client.limits.get('max_output_bytes',100000)-128)
    app = sorted(p for p in allowed_paths if p.startswith('/app/'))
    if len(json.dumps(app))>36000:
        raise ProtocolError("Application path list exceeds transfer limit")
    for name in app:
        _path(name,allowed_paths)
    roots = _ROOTS + (('/app/output',) if verify else ())
    single = [p for p in app if not any(p.startswith(r+'/') for r in roots)]
    rows = await _rpc(client,'scan',roots,limit,single,app)
    if isinstance(rows,dict):
        try:
            rows = json.loads(await _slice(client,rows))
        except (ValueError,RecursionError) as exc:
            raise ProtocolError("Malformed inventory") from exc
    if not isinstance(rows,list) or len(rows)>4096:
        raise ProtocolError("Bad inventory")
    found={}
    total=0
    for row in rows:
        if not isinstance(row,list) or len(row)!=3:
            raise ProtocolError("Bad inventory row")
        name,size,digest=row
        _path(name,allowed_paths)
        if (name in found or type(size)!=int or size<0 or not isinstance(digest,str)
                or not _SHA.fullmatch(digest)):
            raise ProtocolError("Invalid inventory data")
        found[name]=(size,digest)
        total+=size
    if total>1024**3:
        raise ProtocolError("Transfer exceeds 1 GiB")
    return found


async def mirror(client, inputs, *, allowed_paths=()):
    """Copy all regular project files, retaining absolute paths beneath inputs."""
    allowed_paths = frozenset(allowed_paths)
    inventory = await _scan(client,allowed_paths)
    inputs.mkdir(parents=True,exist_ok=False)
    try:
        for name,(size,expected) in inventory.items():
            local = inputs/_path(name,allowed_paths).relative_to('/')
            local.parent.mkdir(parents=True,exist_ok=True)
            digest = hashlib.sha256()
            with local.open('xb') as f:
                if size<=10_000_000:
                    data = await asyncio.wait_for(client.read_file(name),60)
                    f.write(data)
                    digest.update(data)
                else:
                    for offset in range(0,size,_CHUNK):
                        length = min(size-offset,_CHUNK)
                        data = await _slice(client,await _rpc(client,'part',name,offset,length,size))
                        if len(data)!=length:
                            raise ProtocolError("Short task slice")
                        f.write(data)
                        digest.update(data)
                if f.tell()!=size or digest.hexdigest()!=expected:
                    raise ProtocolError("Source changed: "+name)
        return {path:value[1] for path,value in inventory.items()}
    except BaseException:
        shutil.rmtree(inputs)
        raise


async def verify_outputs(client, artifacts, sources, *, writable=(), allowed_paths=()):
    """Require declared digests and unchanged sources except named templates."""
    if not isinstance(artifacts,list) or not artifacts:
        raise ProtocolError("Missing output manifest")
    expected={}
    permitted=set(writable)
    allowed_paths = frozenset(allowed_paths)
    for item in artifacts:
        if not isinstance(item,dict):
            raise ProtocolError("Invalid output declaration")
        name,size,digest = item.get('path'),item.get('size'),item.get('sha256')
        _path(name,allowed_paths)
        if name.startswith('/app/') and name not in allowed_paths:
            raise ProtocolError("Application output requires explicit permission")
        if (name in expected or (name in sources and name not in permitted)
                or type(size)!=int or size<=0 or not isinstance(digest,str)
                or not _SHA.fullmatch(digest)):
            raise ProtocolError("Unapproved output: "+name)
        expected[name]=(size,digest)
    observed = await _scan(client,allowed_paths,verify=True)
    for name,digest in sources.items():
        if name not in expected and observed.get(name,(None,None))[1]!=digest:
            raise ProtocolError("Modified input: "+name)
    for name,item in expected.items():
        if observed.get(name)!=item:
            raise ProtocolError("Output changed: "+name)
    # A packaged submission may be assembled in place. Only admit regular
    # neighbours that the checked archive contains at the same relative path.
    from .artifact_checks import check_files
    archives = [f for f in artifacts if f['path'].lower().endswith('.zip')]
    groups = {}
    for name in sorted(observed.keys()-sources.keys()-expected.keys()):
        p = _path(name,allowed_paths)
        if not {'output','outputs'}.intersection(p.parts[1:-1]):
            continue
        matches = [f for f in archives if PurePosixPath(f['path']).parent in p.parents]
        if len(matches)!=1:
            raise ProtocolError("Unexpected output: "+name)
        archive=matches[0]['path']
        relative=str(p.relative_to(PurePosixPath(archive).parent))
        groups.setdefault(archive,{})[relative]=list(observed[name])
    for f in archives:
        if f['path'] in groups:
            await check_files(client,[f],companions=groups[f['path']])
