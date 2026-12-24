"""Local, fixed-template, linear static axial bar checks in N, mm and MPa."""

import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile


_ENGINES = ("calculix", "code_aster", "pymapdl")
_FIELDS = ("length_mm", "area_mm2", "young_mpa", "force_n")
_THERMAL = ("length_mm", "area_mm2", "young_mpa", "alpha_per_k", "delta_t_k")
_TOL = 0.001


def example(engine: str) -> dict:
    if engine not in _ENGINES:
        raise ValueError("unsupported FEA engine")
    return dict(length_mm=1000, area_mm2=100, young_mpa=200000, force_n=10000, mode="solve")


def _number(value) -> float:
    if type(value) not in (int, float) or not 1e-6 <= value <= 1e12:
        raise ValueError("bar inputs must be positive numbers from 1e-6 to 1e12")
    return float(value)


def _brick(length, area, young, expansion=""):
    # Linear brick under uniform end traction. The planes x=0, y=0
    # and z=0 restrain only their normal component, allowing Poisson strain.
    side = math.sqrt(area)
    return f"""*HEADING
Axial bar N mm MPa K
*NODE,NSET=ALLN
1,0,0,0
2,{length},0,0
3,{length},{side},0
4,0,{side},0
5,0,0,{side}
6,{length},0,{side}
7,{length},{side},{side}
8,0,{side},{side}
*ELEMENT,TYPE=C3D8,ELSET=BAR
1,1,2,3,4,5,6,7,8
*MATERIAL,NAME=MAT
*ELASTIC
{young},0.3
{expansion}*SOLID SECTION,ELSET=BAR,MATERIAL=MAT
*NSET,NSET=ROOT
1,4,5,8
*NSET,NSET=SIDE
1,2,5,6
*NSET,NSET=BASE
1,2,3,4
*NSET,NSET=ENDLOAD
2,3,6,7
*NSET,NSET=TIP
2
*BOUNDARY
ROOT,1,1
SIDE,2,2
BASE,3,3
"""


def _calculix(length, area, young, force):
    return {"bar.inp": _brick(length, area, young) + f"""*STEP
*STATIC
*CLOAD
ENDLOAD,1,{force / 4}
*NODE PRINT,NSET=TIP
U
*END STEP
"""}


def _heated_brick(length, area, young, alpha, rise):
    # Temperature is relative to a stress-free reference. The second step
    # holds the hot end at its original position, with lateral strain free.
    base = _brick(length, area, young, f"*EXPANSION,ZERO=0.\n{alpha}\n")
    return {"bar.inp": base + f"""*INITIAL CONDITIONS,TYPE=TEMPERATURE
ALLN,0.
*STEP
*STATIC
*TEMPERATURE
ALLN,{rise}
*NODE PRINT,NSET=TIP
U
*END STEP
*STEP
*STATIC
*BOUNDARY
ENDLOAD,1,1
*NODE PRINT,NSET=ENDLOAD
RF
*END STEP
"""}


def _aster(length, area, young, force):
    return {"bar.export": """P actions make_etude
P version stable
P time_limit 30
P memory_limit 1024
P ncpus 1
F comm bar.comm D 1
F mail bar.mail D 20
F libr tip.txt R 80
""", "bar.mail": f"""TITRE
Axial tension N mm MPa
FINSF
COOR_3D
 N1 0. 0. 0.
 N2 {length} 0. 0.
FINSF
SEG2
 M1 N1 N2
FINSF
GROUP_MA
 BAR
 M1
FINSF
GROUP_NO
 ROOT
 N1
FINSF
GROUP_NO
 TIP
 N2
FINSF
FIN
""", "bar.comm": f"""DEBUT()
mesh = LIRE_MAILLAGE(FORMAT='ASTER', UNITE=20)
model = AFFE_MODELE(MAILLAGE=mesh, AFFE=_F(
    GROUP_MA='BAR', PHENOMENE='MECANIQUE', MODELISATION='BARRE'))
geom = AFFE_CARA_ELEM(MODELE=model, BARRE=_F(
    GROUP_MA='BAR', SECTION='GENERALE', CARA='A', VALE={area}))
mat = DEFI_MATERIAU(ELAS=_F(E={young}, NU=0.3))
field = AFFE_MATERIAU(MAILLAGE=mesh, AFFE=_F(TOUT='OUI', MATER=mat))
load = AFFE_CHAR_MECA(MODELE=model, DDL_IMPO=(
    _F(GROUP_NO='ROOT', DX=0., DY=0., DZ=0.),
    _F(GROUP_NO='TIP', DY=0., DZ=0.)),
    FORCE_NODALE=_F(GROUP_NO='TIP', FX={force}))
result = MECA_STATIQUE(MODELE=model, CHAM_MATER=field, CARA_ELEM=geom,
    EXCIT=_F(CHARGE=load))
tip = POST_RELEVE_T(ACTION=_F(INTITULE='tip', OPERATION='EXTRACTION',
    RESULTAT=result, NOM_CHAM='DEPL', GROUP_NO='TIP', NOM_CMP='DX'))
IMPR_TABLE(TABLE=tip, NOM_PARA='DX', UNITE=80)
FIN()
"""}


def _mapdl(length, area, young, force):
    return {"bar.dat": f"""/PREP7
ET,1,LINK180
MP,EX,1,{young}
SECTYPE,1,LINK
SECDATA,{area}
N,1,0,0,0
N,2,{length},0,0
TYPE,1
MAT,1
SECNUM,1
E,1,2
D,1,ALL
D,2,UY
D,2,UZ
F,2,FX,{force}
FINISH
/SOLU
ANTYPE,STATIC
SOLVE
FINISH
/POST1
SET,LAST
PRNSOL,U,COMP
"""}


# Use a separate interpreter to bound startup and solve time. Never attach
# to an existing instance, inherit a remote destination or accept user APDL.
_MAPDL_DRIVER = """
import os, sys
from pathlib import Path
from ansys.mapdl.core import launch_mapdl
solver = launch_mapdl(exec_file=sys.argv[1], run_location=os.getcwd(),
                      start_instance=True, nproc=1, start_timeout=30,
                      transport_mode='wnua' if os.name == 'nt' else 'uds')
try:
    solver.input('bar.dat')
    tip = solver.get_value('NODE', 2, 'U', 'X')
    Path('tip.txt').write_text(str(float(tip)))
finally:
    solver.exit()
"""


def _command(engine):
    if engine == "pymapdl":
        if os.environ.get("SMATER_ALLOW_PYMAPDL") != "1":
            return None, "Licensed local execution requires operator SMATER_ALLOW_PYMAPDL=1"
        binary = os.environ.get("PYMAPDL_MAPDL_EXEC") or shutil.which("ansys")
        if not binary or not os.path.isabs(binary) or not os.path.isfile(binary) or not os.access(binary, os.X_OK):
            return None, "Provide an installed local executable via PYMAPDL_MAPDL_EXEC"
        return [sys.executable, "-I", "-c", _MAPDL_DRIVER, binary], None
    if engine == "calculix":
        binary = shutil.which("ccx")
        return ([binary, "-i", "bar"], None) if binary else (None, "ccx unavailable")
    binary = shutil.which("run_aster") or shutil.which("as_run")
    return ([binary, "bar.export"], None) if binary else (None, "run_aster/as_run unavailable")


def _run(command, directory):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYMAPDL_", "ANSYS_PLATFORM_INSTANCEMANAGEMENT_", "SLURM_"))}
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    with subprocess.Popen(command, cwd=directory, env=env, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            return proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            raise


def _finite(value):
    number = float(value.upper().replace("D", "E"))
    if not math.isfinite(number):
        raise ValueError("non-finite solver result")
    return number


def _outputs(engine, directory, thermal, area):
    path = directory / ("bar.dat" if engine == "calculix" else "tip.txt")
    if path.stat().st_size > 65536:
        raise ValueError("unexpected output size")
    lines = path.read_text().splitlines()
    if engine != "calculix":
        rows = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
        if engine == "code_aster":
            header, value = rows
            if header != "DX":
                raise ValueError("unexpected displacement column")
        else:
            value, = rows
        return {"displacement_mm": _finite(value)}

    rows = [line.split() for line in lines if line.strip()]
    if rows[:2] == [["S", "T", "E", "P", "1"], ["INCREMENT", "1"]]:
        rows = rows[2:]
    header, data, *remaining = rows
    if (header[:5] != ["displacements", "(vx,vy,vz)", "for", "set", "TIP"]
            or data[0] != "2" or len(data) != 4):
        raise ValueError("unexpected node output")
    displacement = _finite(data[1])
    if not thermal:
        if remaining:
            raise ValueError("unexpected additional output")
        return {"displacement_mm": displacement}
    if remaining[:2] == [["S", "T", "E", "P", "2"], ["INCREMENT", "1"]]:
        remaining = remaining[2:]
    header, *forces = remaining
    if (header[:5] != ["forces", "(fx,fy,fz)", "for", "set", "ENDLOAD"]
            or len(forces) != 4 or any(len(row) != 4 for row in forces)
            or {row[0] for row in forces} != {"2", "3", "6", "7"}):
        raise ValueError("incomplete end reaction")
    reaction = sum(_finite(row[1]) for row in forces)
    return dict(free_expansion_mm=displacement, reaction_n=reaction, stress_mpa=reaction / area)


def execute(engine: str, spec: dict) -> dict:
    """Compare axial tension or uniform heating with a linear elastic solution."""
    if engine not in _ENGINES or not isinstance(spec, dict):
        raise ValueError("unsupported engine or axial bar input")
    thermal = engine == "calculix" and spec.get("model") == "thermal_bar"
    fields = _THERMAL if thermal else _FIELDS
    allowed = {*fields, "mode"}
    if thermal:
        allowed.add("model")
    if set(spec) - allowed:
        raise ValueError("unsupported axial bar field")
    mode = spec.get("mode", "solve")
    if mode not in ("solve", "deck"):
        raise ValueError("mode must be solve or deck")
    values = [_number(spec.get(key)) for key in fields]
    length, area, young = values[:3]
    if thermal:
        alpha, rise = values[3:]
        strain = alpha * rise
        stress = -young * strain
        reference = dict(free_expansion_mm=length * strain, reaction_n=stress * area, stress_mpa=stress)
        generator = _heated_brick
        model = "thermal_bar"
    else:
        stress = values[3] / area
        strain = stress / young
        reference = dict(displacement_mm=length * strain)
        generator = {"calculix": _calculix, "code_aster": _aster, "pymapdl": _mapdl}[engine]
        model = "linear elastic axial tension"
    if strain > .01:
        raise ValueError("linear axial benchmark requires strain <= 0.01")
    decks = generator(*values)
    result = dict(engine=engine, status="UNKNOWN", model=model, stress_mpa=stress,
                  relative_tolerance=_TOL, decks=decks)
    result.update({"analytical_" + key: value for key, value in reference.items()})
    if mode == "deck":
        return dict(result, reason="Generated inputs only, solver not run")
    command, reason = _command(engine)
    if not command:
        return dict(result, reason=reason)
    try:
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for name, data in decks.items():
                (directory / name).write_text(data)
            code = _run(command, directory)
            if code:
                return dict(result, reason=f"Local {engine} execution failed", exit_code=code)
            measured = _outputs(engine, directory, thermal, area)
    except subprocess.TimeoutExpired:
        return dict(result, reason="Local solver exceeded 60 seconds")
    except (OSError, ValueError):
        return dict(result, reason="Local solver unavailable or missing valid response")
    errors = [abs((measured[key] - value) / value) for key, value in reference.items()]
    if not all(math.isfinite(error) for error in errors):
        return dict(result, reason="Invalid solver response magnitude")
    error = max(errors)
    result.update({"solver_" + key: value for key, value in measured.items()})
    return dict(result, status="PASS" if error <= _TOL else "FAIL", relative_error=error)
