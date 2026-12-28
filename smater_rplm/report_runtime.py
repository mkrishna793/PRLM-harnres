"""Offline ReportLab distribution for isolated PLE Python cells."""
import asyncio
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import secrets
from zipfile import ZipFile, ZIP_DEFLATED


@lru_cache(maxsize=1)
def archive():
    """Package only the installed pure Python library and its font assets."""
    import reportlab
    root=Path(reportlab.__file__).parent
    buf=BytesIO()
    with ZipFile(buf,'w',compression=ZIP_DEFLATED) as z:
        for p in sorted(root.rglob('*')):
            if not (p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve())):
                continue
            rel=p.relative_to(root)
            if p.suffix=='.py' or (rel.parts[0]=='fonts' and p.suffix in {'.afm','.pfb','.ttf','.txt'}):
                z.write(p,'reportlab/'+rel.as_posix())
    data=buf.getvalue()
    return data,sha256(data).hexdigest()


async def install(client):
    """One immutable bundle per connection. No changes to the original Docker image."""
    if not hasattr(client,'_report_lock'):
        client._report_lock=asyncio.Lock()
    async with client._report_lock:
        if not hasattr(client,'_report_zip'):
            data,digest=await asyncio.to_thread(archive)
            path='/tmp/smater-report-'+secrets.token_hex(16)+'.zip'
            if await client.write_file(path,data)!=len(data):
                raise ValueError("ReportLab transfer incomplete")
            client._report_zip=(path,digest)
        return client._report_zip
