"""Register a local stdio entry without replacing unrelated Antigravity configuration."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
NAME="smater-rplm"


def install(config,docker_context=None):
    config=Path(config)
    if config.is_symlink():
        raise ValueError("refusing a linked configuration")
    config.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    raw=config.read_bytes() if config.exists() else None
    doc=json.loads(raw) if raw is not None else {}
    if not isinstance(doc,dict) or not isinstance(doc.setdefault("mcpServers",{}),dict):
        raise ValueError("unexpected MCP configuration")
    servers=doc["mcpServers"]
    spec={"command":str(ROOT/"smater"),"args":["mcp"]}
    if docker_context:
        spec["env"]={"DOCKER_CONTEXT":docker_context}
    if servers.get(NAME)==spec:
        return None
    if NAME in servers:
        raise ValueError("existing different Smater registration; refusing to overwrite")
    servers[NAME]=spec
    backup=None
    if raw is not None:
        backup=config.with_name(config.name+".pre-smater-"+uuid4().hex+".bak")
        fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    with tempfile.NamedTemporaryFile("w",dir=config.parent,delete=False) as tmp:
        json.dump(doc,tmp,ensure_ascii=False,indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        if config.is_symlink() or (config.read_bytes() if config.exists() else None)!=raw:
            raise ValueError("configuration changed while registering")
        os.replace(tmp.name,config)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return backup


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--docker-context")
    p.add_argument("--workspace",type=Path,help="Optional dedicated empty Antigravity workspace")
    args=p.parse_args()
    os.umask(0o077)
    if not (ROOT/".venv/bin/python").exists() or not os.access(ROOT/"smater",os.X_OK):
        sys.exit("install Smater first")
    if args.workspace:
        dest=args.workspace.expanduser()
        if dest.is_symlink():
            sys.exit("expected a dedicated workspace")
        dest.mkdir(exist_ok=True,parents=True,mode=0o700)
        rules=(ROOT/"examples/antigravity-rules.md").read_text()
        target=dest/"AGENTS.md"
        if not any(dest.iterdir()):
            with target.open("x") as out:
                out.write(rules)
        elif not target.is_file() or target.read_text()!=rules:
            sys.exit("use a dedicated empty workspace")
    conf=Path.home()/".gemini/config/mcp_config.json"
    backup=install(conf,args.docker_context)
    print("Registered",NAME,"in",conf)
    if backup:
        print("Backup",backup)
