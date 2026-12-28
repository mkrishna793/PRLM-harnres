"""Check task-side artifacts after verify_outputs has authorized each path.

Only structural and format checks. No formula calculation, CAD interpretation,
Python execution, archive extraction or local parsing of delivered payloads.
"""
import json
import re
import shlex
from pathlib import PurePosixPath

from .ple_transport import ProtocolError


_REMOTE = r"""
import csv, hashlib, io, json, math, os, posixpath, re, stat, sys, zipfile
try:
    from defusedxml import ElementTree as ET
except ImportError:
    from xml.etree import ElementTree as ET
try:
    from PIL import Image
except ImportError:
    Image = None
try:
    import yaml
except ImportError:
    yaml = None
from pathlib import PurePosixPath
import unicodedata
BASE = ''
members = 0
expanded = 0

def require(condition, message):
    if not condition:
        raise ValueError(message)

def read(name, size):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(BASE or '/', flags)
    try:
        for part in PurePosixPath(name).parts[1:-1]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        f = os.open(PurePosixPath(name).name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(f,'rb') as stream:
        info = os.fstat(f)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == size,
                'not a regular file of declared size')
        return stream.read(size+1)

def unique(pairs):
    data = dict(pairs)
    require(len(data)==len(pairs),'duplicate JSON keys')
    return data

def number(s):
    x = float(s)
    require(math.isfinite(x),'nonfinite JSON number')
    return x

def xml(data):
    require(len(data)<=32*1024**2 and b'\0' not in data and
            b'<!DOCTYPE' not in data.upper() and b'<!ENTITY' not in data.upper(),
            'oversized or unsafe XML')
    return ET.fromstring(data.decode('utf-8-sig'))

def tag(e):
    return e.tag.rsplit('}',1)[-1]

def office(z, ext, names):
    if ext == 'pptx':
        main = 'ppt/presentation.xml'
        require({main,'[Content_Types].xml','_rels/.rels'} <= names,'incomplete Office package')
        require(tag(xml(z.read('[Content_Types].xml')))=='Types','missing content types')
        roots = xml(z.read('_rels/.rels'))
        require(any(r.get('Target','').lstrip('/') == main and
                    r.get('Type','').endswith('/officeDocument') for r in roots),'missing root relationship')
        root = xml(z.read(main))
        require(tag(root)=='presentation','missing presentation root')
        return
    book = ext in ('xlsx','xlsm')
    main = 'xl/workbook.xml' if book else 'word/document.xml'
    require({main,'[Content_Types].xml','_rels/.rels'} <= names,'incomplete Office package')
    require(tag(xml(z.read('[Content_Types].xml')))=='Types','missing content types')
    roots = xml(z.read('_rels/.rels'))
    require(any(r.get('Target','').lstrip('/') == main and
                r.get('Type','').endswith('/officeDocument') for r in roots),'missing root relationship')
    root = xml(z.read(main))
    if not book:
        require(tag(root)=='document' and any(tag(e)=='body' and len(e) for e in root),
                'missing Word body')
        return
    require(tag(root)=='workbook','missing workbook')
    sheets = [s for s in root.iter() if tag(s)=='sheet']
    require(sheets and any(s.get('state','visible')=='visible' for s in sheets),'no visible sheet')
    rels = xml(z.read('xl/_rels/workbook.xml.rels'))
    targets = unique([(r.attrib['Id'],r.attrib['Target']) for r in rels])
    seen = set()
    for s in sheets:
        label = s.attrib['name'].casefold()
        require(label and label not in seen,'duplicate sheet name')
        seen.add(label)
        rid, = [v for k,v in s.attrib.items() if k.endswith('}id')]
        path = posixpath.normpath(posixpath.join('xl',targets[rid])).lstrip('/')
        require(path.startswith('xl/') and path in names,'unresolved sheet')
        part = xml(z.read(path))
        require(tag(part)=='chartsheet' or (tag(part)=='worksheet' and
                any(tag(c)=='sheetData' for c in part)),'malformed worksheet')

def container(data,ext,depth):
    global members, expanded
    require(depth<=3 and data.startswith(b'PK\x03\x04'),'bad or excessively nested ZIP')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        end = len(data)-22-len(z.comment)
        require(end>=0 and data[end:end+4]==b'PK\x05\x06' and
                int.from_bytes(data[end+20:end+22],'little')==len(z.comment) and
                min(i.header_offset for i in z.infolist())==0,
                'unexpected archive prefix or trailing bytes')
        names, seen, parents, files = set(), set(), set(), set()
        for item in z.infolist():
            members += 1
            expanded += item.file_size
            require(members<=2048 and expanded<=256*1024**2 and item.file_size<=96*1024**2,
                    'archive exceeds resource limits')
            n = item.filename
            path = n[:-1] if item.is_dir() else n
            require(n==item.orig_filename and n.isprintable() and len(n)<=1024 and
                    ':' not in n and '\\' not in n and all(p not in ('','.','..') for p in path.split('/')),
                    'unsafe archive member')
            key = unicodedata.normalize('NFC',path).casefold()
            ancestors = {str(p) for p in PurePosixPath(key).parents}
            require(key not in seen and (item.is_dir() or key not in parents)
                    and not ancestors.intersection(files),'archive path collision')
            seen.add(key)
            parents.update(ancestors)
            mode = stat.S_IFMT(item.external_attr >> 16)
            require(mode in (0,stat.S_IFDIR if item.is_dir() else stat.S_IFREG) and
                    not item.flag_bits & 1 and item.compress_type in (0,8),'unsafe member type')
            if item.is_dir():
                require(not item.file_size,'unexpected directory data')
                continue
            files.add(key)
            names.add(n)
            body = z.read(item)
            require(len(body)==item.file_size,'truncated ZIP entry')
            if ext=='zip':
                if depth == 0 and n in companions:
                    require(companions[n]==[len(body),hashlib.sha256(body).hexdigest()],
                            'archive differs from '+n)
                    del companions[n]
                check(n,body,depth+1)
            else:
                require(not key.endswith(('.bin','.exe','.vbs','.zip','.js')) and
                        '/embeddings/' not in key and not body.startswith(b'PK\x03\x04'),
                        'unsupported embedded package')
                if key.endswith(('.xml','.rels')):
                    xml(body)
        require(names,'empty archive')
        if ext!='zip':
            office(z,ext,names)

def check(name,data,depth):
    ext = PurePosixPath(name).suffix[1:].lower()
    require(data,'empty file')
    if ext in ('zip','docx','xlsx','xlsm','pptx'):
        container(data,ext,depth)
    elif ext=='pdf':
        require(data.startswith(b'%PDF-') and b'startxref' in data[-2048:] and
                data.rstrip().endswith(b'%%EOF'),'incomplete PDF envelope')
    elif ext=='py':
        compile(data, '<submission>', 'exec', dont_inherit=True)
        require(data.strip(),'empty Python script')
    elif ext in ('png','jpg','jpeg','webp','tif','tiff','bmp'):
        if Image is not None:
            with Image.open(io.BytesIO(data)) as img:
                w, h = img.size
                require(w > 0 and h > 0 and w * h <= 64_000_000,'image dimensions out of bounds')
                img.verify()
        elif ext=='png':
            require(len(data)>=24 and data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16]==b'IHDR',
                    'invalid PNG header')
            w, h = int.from_bytes(data[16:20],'big'), int.from_bytes(data[20:24],'big')
            require(w > 0 and h > 0 and w * h <= 64_000_000,'image dimensions out of bounds')
        elif ext in ('jpg','jpeg'):
            require(len(data)>=4 and data.startswith(b'\xff\xd8\xff'),'invalid JPEG header')
        elif ext=='webp':
            require(len(data)>=12 and data[:4]==b'RIFF' and data[8:12]==b'WEBP','invalid WEBP header')
        elif ext in ('tif','tiff'):
            require(len(data)>=8 and data[:4] in (b'II*\x00',b'MM\x00*'),'invalid TIFF header')
        elif ext=='bmp':
            require(len(data)>=26 and data[:2]==b'BM','invalid BMP header')
    elif ext in ('step','stp'):
        text = data.decode('latin-1')
        require(text.strip() and '\0' not in text,'empty or binary STEP')
        require(text.lstrip().startswith('ISO-10303-21;') and
                text.rstrip().endswith('END-ISO-10303-21;'),'invalid STEP envelope')
    elif ext=='stl':
        binary_ok = (len(data) >= 84 and
                     len(data) == 84 + 50 * int.from_bytes(data[80:84],'little'))
        ascii_ok = False
        if not binary_ok:
            text = data.decode('latin-1')
            stripped = text.strip().lower()
            ascii_ok = bool(stripped and '\0' not in text and
                            stripped.startswith('solid') and 'endsolid' in stripped)
        require(binary_ok or ascii_ok,'invalid STL envelope')
    elif ext=='obj':
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('latin-1')
        require(text.strip() and '\0' not in text,'empty or binary OBJ')
        require(any(line.lstrip().startswith(('v ','vt ','vn ','f ','g ','o ','#','mtllib ','usemtl '))
                    for line in text.splitlines()),'missing OBJ geometry directives')
    elif ext in ('svg','xml'):
        root = xml(data)
        if ext=='svg':
            require(tag(root)=='svg','missing SVG root element')
    elif ext in ('yaml','yml'):
        text = data.decode('utf-8-sig')
        require(text.strip() and '\0' not in text,'empty or binary YAML')
        require(text.count('&') <= 64 and text.count('*') <= 128,'excessive YAML anchors or aliases')
        if yaml is not None:
            yaml.safe_load(text)
    elif ext=='ipynb':
        text = data.decode('utf-8-sig')
        require(text.strip() and '\0' not in text,'empty or binary notebook')
        obj = json.loads(text,object_pairs_hook=unique,parse_constant=number,parse_float=number)
        require(isinstance(obj,dict) and isinstance(obj.get('cells'),list),'invalid notebook structure')
    elif ext in ('txt','md','csv','tsv','json','dxf','ifc',
                 'html','htm','tex','bib','inp','m','c','cpp','h','hpp',
                 'sh','sp','cir','net','toml','ini','cfg'):
        text = data.decode('latin-1' if ext in ('dxf','ifc') else 'utf-8-sig')
        require(text.strip() and '\0' not in text,'empty or binary text')
        if ext=='json':
            json.loads(text,object_pairs_hook=unique,parse_constant=number,parse_float=number)
        elif ext in ('csv','tsv'):
            rows = csv.reader(io.StringIO(text,newline=''),delimiter=',' if ext=='csv' else '\t',strict=True)
            header = next(rows)
            require(any(v.strip() for v in header) and all(len(r)==len(header) for r in rows if r),
                    'invalid table row width')
        elif ext=='dxf':
            require(re.search(r'(?m)^ *0 *\r?\nSECTION\s',text) and 'ENDSEC' in text
                    and re.search(r'(?m)^ *0 *\r?\nEOF\s*\Z',text),'invalid ASCII DXF envelope')
        elif ext=='ifc':
            require(text.strip().startswith('ISO-10303-21;') and 'HEADER;' in text and
                    'FILE_SCHEMA' in text and 'DATA;' in text and text.count('ENDSEC;')>=2
                    and text.rstrip().endswith('END-ISO-10303-21;'),'invalid STEP IFC envelope')
    else:
        raise ValueError('unsupported artifact format: '+ext[:32])

path, size, sha, *extra = json.loads(sys.argv[1])
companions = extra[0] if extra else {}
try:
    data = read(path,size)
    require(len(data)==size and hashlib.sha256(data).hexdigest()==sha,'digest mismatch')
    check(path,data,0)
    if companions:
        raise ValueError('Unlisted output '+next(iter(companions)))
    print(json.dumps([sha,members]))
except Exception as exc:
    print(json.dumps(str(exc)[:140]))
    sys.exit(1)
"""


async def check_files(client, artifacts: list[dict], *, companions=None) -> list[dict]:
    """Reject unsupported formats. Caller must authorize output paths before use."""
    if not isinstance(artifacts, list) or not 1 <= len(artifacts) <= 256:
        raise ProtocolError("Missing or excessive artifact declarations")
    seen, receipts = set(), []
    for item in artifacts:
        if not isinstance(item, dict):
            raise ProtocolError("Invalid artifact declaration")
        path, size, sha = (item.get(k) for k in ('path','size','sha256'))
        if (not isinstance(path,str) or not path.startswith(('/filesystem/','/app/'))
                or path in seen or not path.isprintable() or len(path)>1024
                or str(PurePosixPath(path))!=path or '..' in PurePosixPath(path).parts
                or '\\' in path or type(size)!=int or not 0<size<=128*1024**2
                or not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha)):
            raise ProtocolError("Invalid artifact manifest")
        seen.add(path)
        args = [path,size,sha]
        if companions:
            args.append(companions)
        payload=json.dumps(args)
        if len(payload)>96000:
            raise ProtocolError("Too many staging files. Use temporary storage outside output.")
        command = shlex.join(['python3','-I','-c',_REMOTE,payload])
        reply = await client.exec(command, timeout_sec=60)
        if not isinstance(reply,dict):
            raise ProtocolError("Missing task-side result")
        if (reply.get('timed_out') is not False or reply.get('truncated') is not False
                or type(reply.get('exit_code'))!=int or reply.get('exit_code')!=0):
            raise ProtocolError(f"Artifact check failed for {path}: {str(reply.get('output',''))[:160]}")
        try:
            result = json.loads(reply['output'])
            if (not isinstance(result,list) or len(result)!=2 or result[0]!=sha
                    or type(result[1])!=int or not 0<=result[1]<=2048):
                raise ValueError
        except (KeyError,TypeError,ValueError) as exc:
            raise ProtocolError("Invalid task-side receipt") from exc
        receipts.append(dict(path=path,size=size,sha256=sha,format=PurePosixPath(path).suffix[1:].lower(),
                             members=result[1], status='PASS'))
    return receipts
