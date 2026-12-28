"""Build an offline runtime tree without modifying a pinned historical controller."""
import hashlib
import json
from pathlib import Path

from smater_rplm._isolate_worker import artifact  # also exported for operator checks


def stage(dest, *, devin=False):
    """Stage only runtime sources and dependency metadata, never data or secrets."""
    dest = Path(dest)
    root = Path(__file__).resolve().parents[1]
    files = {}
    for package in ("smater_rplm", "smater_ops"):
        for src in sorted((root / package).glob("*.py")):
            if src.is_symlink():
                raise ValueError("Unexpected linked source")
            files[str(src.relative_to(root))] = src.read_text(encoding="utf8")
    for name in ("serve.py", "pyproject.toml", "uv.lock"):
        files[name] = (root/name).read_text(encoding="utf8")
    key = "smater_rplm/autonomous.py"
    marker = "        with AutonomousSession(source,folder/"
    if files[key].count(marker) != 1:
        raise ValueError("Unexpected controller version, review before staging")
    files[key] = files[key].replace(marker, "        from smater_ops.controller import EngineeringSession as ManagedSession\n"
                                           "        with ManagedSession(source,folder/")
    files["smater_rplm/workbench.py"] += "\nfrom smater_ops.quick import calculate, frontier\n"
    key = "smater_rplm/kernel.py"
    allowed = '"engine","assure") or not isinstance(spec,dict)'
    call = 'eng.{name}(json.loads'
    if files[key].count(allowed)!=1 or files[key].count(call)!=1:
        raise ValueError("Unrecognized IPython kernel layout")
    files[key] = files[key].replace(allowed, '"calculate","frontier",'+allowed).replace(
        call, """eng.{name}({'**' if name in ('calculate','frontier') else ''}json.loads""")
    key="serve.py"
    old='with TemporaryDirectory(prefix="smater-") as folder:'
    if files[key].count(old)!=1:
        raise ValueError("Unrecognized PLE server layout")
    files[key]=files[key].replace("from tempfile import TemporaryDirectory",
        "from smater_ops.recovery import run_directory").replace(old,
        'with run_directory(os.environ.get("SMATER_RUN_ROOT")) as folder:')
    if devin:
        entry="smater_rplm/autonomous.py"
        files[entry]=files[entry].replace("from smater_ops.controller import EngineeringSession as ManagedSession",
            "from smater_ops.app_state import DevinEngineeringSession as ManagedSession")
        key="smater_rplm/codex_harbor.py"
        for before,after in (
            ('"model_name":"codex-interactive"', '"model_name":"smater-interactive"'),
            ('"pids_limit":4096', '"pull_policy":"never","pids_limit":4096'),
            ('"delete":True', '"delete":True,"force_build":False')):
            if files[key].count(before)!=1:
                raise ValueError("Review Harbor configuration before packaging")
            files[key]=files[key].replace(before,after)
    for name, text in files.items():
        if name.endswith(".py"):
            compile(text, name, "exec")
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    manifest = {}
    for name, text in files.items():
        path = dest/name
        path.parent.mkdir(exist_ok=True)
        data = text.encode()
        with path.open("xb") as stream:
            stream.write(data)
        manifest[name] = hashlib.sha256(data).hexdigest()
    (dest/"runtime.json").write_text(json.dumps(manifest, sort_keys=True, indent=2)+"\n")
    return manifest
