"""Rank real, installed SDK methods. A suggestion never authorizes a calculation."""
from functools import lru_cache
import inspect
import re
from smater_rplm import smater_eng

# Vocabulary describes physical quantities and interfaces, never a project or a file.
_HINTS={
    "three_phase":"electrical current power motor voltage load feeder",
    "voltage_drop":"electrical conductor cable feeder voltage impedance",
    "fault_current":"fault electrical impedance circuit",
    "head_loss":"mechanical pipe pressure flow pump hydraulic civil",
    "affinity":"fan pump speed flow mechanical",
    "lmtd":"heat exchanger thermal mechanical temperature",
    "ntu":"heat exchanger thermal effectiveness",
    "moist_air":"hvac mechanical humidity psychrometrics",
    "manning":"civil open channel hydraulic flow drain slope",
    "bearing":"soil foundation geotechnical civil capacity",
    "settlement":"geotechnical soil foundation civil settlement",
    "compression":"structural column buckling steel compression",
    "rectangular_rc":"structural concrete beam flexure shear reinforcement",
    "stress":"mechanical structural stress bending axial moment",
    "balance":"conservation flow energy mass power residual",
    "drive_power":"pump hydraulic flow mechanical motor efficiency power",
}
def _tokens(s):
    return set(re.findall("[a-z0-9]+",s.lower()))-{"and","for","with","from","the","value","to","a","of"}

@lru_cache(maxsize=1)
def catalog():
    return {name:(inspect.signature(fn),_tokens(" ".join((name,_HINTS.get(name,""),
             inspect.getdoc(fn) or "",*inspect.signature(fn).parameters))))
        for name,fn in vars(smater_eng).items() if inspect.isfunction(fn)
        and not name.startswith("_") and fn.__module__==smater_eng.__name__
        and name not in ("optimize","nodal")}

def recommend(query,inputs,limit=5):
    if not isinstance(query,str) or not isinstance(inputs,dict):
        raise ValueError("use a question and named inputs")
    terms=_tokens(query[:3500])
    rows=[]
    for name,(sig,tokens) in catalog().items():
        common=tokens&terms
        known=set(inputs)&sig.parameters.keys()
        if not common and not known:continue
        missing=[k for k,p in sig.parameters.items() if p.default is inspect.Parameter.empty and k not in inputs]
        extra=sorted(set(inputs)-sig.parameters.keys())
        score=(len(known)*5+len(common)+3*(name in terms)-len(extra))
        rows.append((-score,name,dict(name=name,missing=missing,extra=extra,signature=str(sig))))
    return [r[2] for r in sorted(rows)[:limit]]

