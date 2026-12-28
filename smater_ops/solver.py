"""Unprivileged, standard-library-only client for one Smater assignment."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import urlsplit


def post(base,endpoint,token,data,local=False):
    addr=urlsplit(base)
    if not addr.hostname or addr.username or addr.password or addr.query or addr.fragment:
        raise ValueError("expected a broker URL")
    if addr.scheme=="https":
        client=http.client.HTTPSConnection(addr.hostname,addr.port,timeout=45)
    elif local and addr.scheme=="http" and addr.hostname=="127.0.0.1":
        client=http.client.HTTPConnection(addr.hostname,addr.port,timeout=45)
    else:
        raise ValueError("HTTPS required for remote calls")
    try:
        client.request("POST",addr.path.rstrip("/")+"/"+endpoint,json.dumps(data,allow_nan=False).encode(),
                       {"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        r=client.getresponse()
        if r.status not in (200,201,202):
            raise ValueError("HTTP "+str(r.status)+"; inspect next before retrying")
        raw=r.read(32_000_001)
        if len(raw)>32_000_000:
            raise ValueError("oversize response")
        return json.loads(raw)
    except http.client.HTTPException as exc:
        raise ConnectionError(f"broker connection error: {type(exc).__name__}") from exc
    finally:
        client.close()


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["next","reply"])
    p.add_argument("ident",nargs="?")
    p.add_argument("--wait",type=int,default=90)
    p.add_argument("--full",action="store_true")
    p.add_argument("--then-next",action="store_true",help="after reply, wait for the next decision")
    a=p.parse_args()
    token=os.environ.get("SMATER_TASK_KEY")
    base=os.environ.get("SMATER_URL")
    if not token or not base:
        p.error("Use the provided SMATER_TASK_KEY and SMATER_URL session secrets")
    if a.action=="reply":
        if not a.ident or not re.fullmatch("[0-9a-f]{48}",a.ident):
            p.error("expected decision id")
        answer=json.loads(sys.stdin.buffer.read(65537))
        receipt=post(base,"reply",token,dict(id=a.ident,answer=answer),local=True)
        if not a.then_next:
            print(json.dumps(receipt))
            return
    deadline=time.monotonic()+max(0,min(a.wait,600))
    while True:
        result=post(base,"next",token,{},local=True)
        if result["state"]!="waiting" or time.monotonic()>=deadline:
            break
        time.sleep(2)
    if result["state"]=="decision":
        # Only previews from this grant are materialized. No arbitrary remote paths.
        key=hashlib.sha256(token.encode()).hexdigest()[:24]
        root=Path.home()/".smater"/key
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        images=[]
        for i,text in enumerate(result["images"]):
            data=base64.b64decode(text,validate=True)
            if len(data)>10_000_000 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("invalid image")
            with tempfile.NamedTemporaryFile(dir=root,suffix=".png",delete=False) as f:
                f.write(data)
                images.append(f.name)
        result["images"]=images
        digest=hashlib.sha256(result["instructions"].encode()).hexdigest()
        seen=root/digest
        if not a.full and seen.exists():
            result.pop("instructions")
        else:
            seen.touch()
    print(json.dumps(result,ensure_ascii=False,separators=(",",":")))


if __name__=="__main__":
    main()
