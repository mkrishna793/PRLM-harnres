"""Curated optional engineering operations. A probe is not a numeric validation."""
import base64
import importlib.metadata as metadata
import importlib
import json
import os
from pathlib import Path
import shutil
import sys

_GROUPS = {
    "solid": {"build123d": ("build123d", "")},
    "simulation": {"pyspice": ("PySpice", "ngspice"), "xyce": ("", "Xyce|xyce"),
                   "openmodelica": ("", "omc")},
    "fea": {"calculix": ("", "ccx"), "code_aster": ("", "run_aster|as_run"),
            "pymapdl": ("ansys-mapdl-core", "ansys")},
    "design_opt": {"openmdao": ("openmdao", ""), "pymoto": ("pymoto", ""),
                   "pyoptsparse": ("pyoptsparse", "")},
}

def _paths():
    """Only the operator can provide a native prefix. Never search the project tree."""
    setting = os.environ.get("SMATER_SOLVER_PREFIX")
    if not setting:
        return None
    prefix = Path(setting)
    if not prefix.is_absolute() or not (prefix/"bin").is_dir():
        raise ValueError("SMATER_SOLVER_PREFIX needs an absolute installed prefix with bin/")
    return prefix.resolve()

def native_env(env):
    prefix = _paths()
    import sys
    # The MCP launcher may use an absolute venv interpreter without activating it.
    # Resolve provisioned workers there, never in the task's data room.
    bins=[str(Path(sys.executable).parent)]
    if prefix:bins.insert(0,str(prefix/"bin"))
    env["PATH"]=os.pathsep.join(dict.fromkeys(bins+env.get("PATH",os.defpath).split(os.pathsep)))
    return env

def _site(prefix):
    return prefix/"lib"/f"python{sys.version_info.major}.{sys.version_info.minor}"/"site-packages"

def inventory():
    prefix = _paths()
    root = native_env(dict(os.environ))["PATH"]
    result = {}
    for group in _GROUPS.values():
        for key,(package,command) in group.items():
            missing = []
            version = None
            if package:
                try:
                    version = metadata.version(package)
                except metadata.PackageNotFoundError:
                    if key=="pyoptsparse" and prefix:
                        version=next((d.version for d in metadata.distributions(path=[str(_site(prefix))])
                                      if str(d.name).lower()==package), None)
                    if not version:
                        missing.append(package)
            binary = command
            if key=="pymapdl":
                binary = os.getenv("PYMAPDL_MAPDL_EXEC") or command
                if os.getenv("SMATER_ALLOW_PYMAPDL")!="1":
                    missing.append("SMATER_ALLOW_PYMAPDL=1")
            if command and not any(shutil.which(n,path=root) for n in binary.split("|")):
                missing.append(command)
            result[key] = {"requirements":[s for s in (package,command) if s],
                           "detected":not missing,"version":version,"missing":missing}
    return result

def _module(key):
    for module,names in _GROUPS.items():
        if key in names:
            return importlib.import_module("."+module,__package__)
    raise ValueError("unregistered engine")

def example(engine,model=None):
    driver=_module(engine)
    if model is None:
        return driver.example(engine)
    if engine=="calculix" and model=="thermal_bar":
        return dict(model=model,length_mm=1000,area_mm2=100,young_mpa=200000,
                    alpha_per_k=0.000012,delta_t_k=50)
    if engine in {"pyspice","xyce","openmodelica","openmdao"}:
        return driver.example(engine,model)
    raise ValueError("unknown example model for this engine")

def execute(request):
    engine = request.get("engine")
    try:
        if not isinstance(engine,str) or set(request)!={"engine","inputs"} or not isinstance(request["inputs"],dict):
            raise ValueError("expected engine and inputs")
        driver = _module(engine)
        if engine=="pyoptsparse" and (prefix:=_paths()):
            site=str(_site(prefix))
            if site not in sys.path:
                sys.path.append(site)
        row = driver.execute(engine,request["inputs"])
        if row.get("status") not in ("PASS","FAIL","UNKNOWN"):
            raise ValueError("backend returned no verdict")
        json.dumps(row, allow_nan=False)
        return row
    except (ValueError, ImportError, RuntimeError, OSError, KeyError, ArithmeticError, TypeError) as e:
        return {"engine":engine,"status":"UNKNOWN","reason":str(e)[:300]}

def step_bytes(result):
    if result.get('status')!='PASS' or result.get("engine")!="build123d":
        raise ValueError('a passing solid is required')
    data=base64.b64decode(result['step_b64'], validate=True)
    if not data.startswith(b'ISO-10303-21;') or len(data)>2_000_000:
        raise ValueError("invalid STEP export")
    return data

def write_step(result,destination):
    data=step_bytes(result)
    with Path(destination).open("xb") as out:
        out.write(data)
