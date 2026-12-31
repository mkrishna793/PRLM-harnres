"""Fixed offline numerical interfaces. Only the operator can select a Python environment."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby

CATALOG={}
def _add(name,packages,scope,ports,unit,example,expected):
    keys=ports.split()
    CATALOG[name]=dict(packages=packages.split(),scope=scope,inputs=keys,output=unit,
                       example=dict(zip(keys,example,strict=True)),reference=expected)

_add("darcy","fluids","Darcy friction factor, steady full pipe, relative roughness e/D","Re relative_roughness","1",[100000,0.0001],[.0184,.0187])
_add("lmtd","ht","Counterflow exchanger, sensible heat with no temperature crossing","hot_in_K hot_out_K cold_in_K cold_out_K","K",[400,350,300,330],[59.43,59.45])
_add("water_density","CoolProp","Single phase water, check saturation before design use","temperature_K pressure_Pa","kg/m3",[300,101325],[996,997])
_add("water_cp","thermo chemicals","Pure water at specified absolute conditions, no phase change","temperature_K pressure_Pa","J/kg/K",[300,101325],[4150,4200])
_add("air_cp","cantera","Dry ideal air at absolute temperature and pressure","temperature_K pressure_Pa","J/kg/K",[300,101325],[995,1020])
_add("nq","groundhog","Effective friction angle of sand, bearing factor Nq only","phi_deg","1",[30],[18.39,18.42])
_add("concrete","structuralcodes blue-prints","EN 1992-1-1:2004 design compressive strength with explicit national factors","fck_MPa alpha_cc gamma_c","MPa",[30,1,1.5],[19.999,20.001])
_add("beam","PyniteFEA openseespy","Linear elastic simply supported beam with central point load. Two FE solvers and closed form","span_m E_Pa I_m4 area_m2 load_N","m",[4,2e11,1e-4,.01,12000],[.0007999,.0008001])
_add("dc_resistor","lcapy","Ideal steady DC resistor real power","voltage_V resistance_ohm","W",[12,6],[23.999,24.001])
_add("feeder","pandapower","Balanced 3-phase radial constant PQ line. Receiving voltage per unit. No shunts","kv_ll length_km r_ohm_km x_ohm_km MW Mvar","1",[11,1,.2,.1,1,.2],[.9981,.9983])
_add("dss_drop","opendssdirect.py","Balanced 3-phase unity PF, line voltage, stiff source with resistive line","kv_ll length_km r_ohm_km kW","1",[11,1,.2,1000],[.9982,.9985])
_add("si_work","pint forallpeople handcalcs","Collinear constant force over displacement, SI with rendered calculation","force_N displacement_m","J",[12,5],[59.999,60.001])
_add("water_network","wntr","Hazen-Williams steady reservoir pipe flow, SI, fixed demand. Returns pressure head","head_m length_m diameter_m roughness_C demand_m3s","m",[50,100,.2,120,.01],[49.8,50])
_add("storm_pipe","pyswmm swmmio","Single full circular conduit routed with constant upstream inflow and free outfall, kinematic wave","length_m diameter_m slope manning_n inflow_lps","L/s",[40,.5,.01,.013,10],[9.9,10.1])
_add("footprint","shapely geopandas rasterio","Planar rectangular footprint measured in local metric coordinates with full grid coverage","length_m width_m","m2",[4,3],[11.999,12.001])

def discover(query=''):
    terms=query.lower().split()
    return {k:v for k,v in CATALOG.items() if all(t in (k+str(v)).lower() for t in terms)}

def example(key):
    return dict(method=key,inputs=CATALOG[key]['example'].copy())

def confirm(key,value):
    a,b=CATALOG[key]['reference']
    return a<=value<=b

def validate(job):
    if not isinstance(job,dict) or set(job)!={'method','inputs'} or job['method'] not in CATALOG:
        raise ValueError('choose a catalog operation and numeric inputs')
    key=job['method'];args=job['inputs']
    if not isinstance(args,dict) or set(args)!=set(CATALOG[key]['inputs']):
        raise ValueError('required ports '+str(CATALOG[key]['inputs']))
    for name,v in args.items():
        if type(v) not in (int,float) or not 0<=v<=1e15 or (not v and name not in ('Mvar','relative_roughness','x_ohm_km','phi_deg')):
            raise ValueError('invalid '+name)
    if args.get('phi_deg',0)>=90 or args.get('relative_roughness',0)>=1:raise ValueError('out of range')
    if key=='lmtd' and not (args['hot_in_K']>args['hot_out_K']>args['cold_in_K'] and
                           args['hot_in_K']>args['cold_out_K']>args['cold_in_K']):
        raise ValueError('invalid counterflow end temperatures')
    if key=='storm_pipe' and not (.001<=args['slope']<=.5 and 1<=args['length_m']<=2000
            and .05<=args['diameter_m']<=10 and .005<=args['manning_n']<=.15):
        raise ValueError('outside conduit model range')

def worker():
    setting=os.environ.get('SMATER_ENGINE_PYTHON')
    path=Path(setting) if setting else Path.home()/'.smater'/'workers'/'v4'/'bin'/'python'
    if not path.is_absolute() or not path.is_file():raise ValueError('provision offline pack or set SMATER_ENGINE_PYTHON')
    return str(path)

def _run(jobs,timeout):
    with tempfile.TemporaryDirectory(prefix='smater-calc-') as path:
        env=dict(PATH='/usr/bin:/bin',HOME=path,TMPDIR=path,MPLCONFIGDIR=path,
                 OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MPLBACKEND='Agg')
        try:
            result=subprocess.run([worker(),'-I','-B',str(Path(__file__).with_name('_instruments_worker.py').resolve())],
                 input=json.dumps(jobs),capture_output=True,cwd=path,env=env,text=True,timeout=timeout)
        except subprocess.TimeoutExpired:
            return [dict(ok=False,error='worker timeout') for _ in jobs]
        if result.returncode or '@@results@@' not in result.stdout:
            return [dict(ok=False,error='worker exit '+str(result.returncode)+' '+result.stderr[-180:]) for _ in jobs]
        rows=json.loads(result.stdout.split('@@results@@')[-1].splitlines()[0])
        if len(rows)!=len(jobs):raise RuntimeError('partial worker response')
        return rows

def batch(jobs,*,timeout=60):
    if not isinstance(jobs,list) or not 1<=len(jobs)<=128 or not 0<timeout<=120:
        raise ValueError('1..128 studies with bounded worker time')
    groups={}
    for i,job in enumerate(jobs):
        validate(job)
        groups.setdefault(job['method'],{}).setdefault(json.dumps(job,sort_keys=True),[]).append(i)
    answers=[None]*len(jobs)
    def go(entries):
        rows=_run([json.loads(k) for k in entries],timeout)
        for slots,row in zip(entries.values(),rows):
            for i in slots:answers[i]={**row,'reused':i!=slots[0]}
    with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(go,groups.values()))
    return answers
