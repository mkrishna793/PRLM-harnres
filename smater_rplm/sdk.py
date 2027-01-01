"""Install an identical, version-pinned module set into isolated Python namespaces.
No installation on the task image and no downloads during a task.
"""
import base64
from functools import lru_cache
import json
from pathlib import Path
import bz2

@lru_cache(4)
def bundle(extended=True, evidence=True):
    modules={key:Path(__file__).with_name(key+".py").read_text(encoding="utf8")
             for key in ("smater_io","smater_eng","assurance32","evidence34","trace35","register_scope","v2_checks","smater_reports","smater_docs",
                          "rpl_math","rpl_ops","rpl_study","rpl_delivery","rpl","project33","rules33","workflow33","rpl33")}
    if evidence:
        modules["evidence43"]=Path(__file__).with_name("evidence43.py").read_text(encoding="utf8")
        for key in ("authority44","documentation"):
            modules[key]=Path(__file__).with_name(key+".py").read_text(encoding="utf8")
    if extended:
        for key in ("explore40","studio","closure40","rlb_graph","rlb_engine","rlb_delivery","research51","extract52","rlb"):
            modules[key]=Path(__file__).with_name(key+".py").read_text(encoding="utf8")
    return base64.b64encode(bz2.compress(json.dumps(modules,ensure_ascii=False,separators=(",",":")).encode(),9)).decode()

def bootstrap():
    """Return a standalone Python prelude. Pipe it to python -I -B - via stdin.

    The embedded SDK can exceed the single command argument limit on Linux.
    Only append trusted source, and use the isolated task kernel for solver code.
    """
    return f"""import sys, types, json, bz2, base64
def _load_smater():
    sdk=types.ModuleType("smater")
    sdk.__version__="5.2.0"
    for name,source in json.loads(bz2.decompress(base64.b64decode({bundle()!r}))).items():
        m=types.ModuleType(name)
        exec(compile(source,"<"+name+">","exec"),m.__dict__)
        if name=="smater_eng":
            import hashlib
            m._revision=hashlib.sha256(source.encode()).hexdigest()
        sys.modules[name]=m
        setattr(sdk,dict(assurance32="assurance",smater_eng='eng',smater_io='io',v2_checks='verify',smater_docs='docs',smater_reports='reports').get(name,name),m)
    sdk.opt=sdk.eng
    if hasattr(sdk,"studio"):
        sdk.closure=sdk.closure40
        sdk.explore=sdk.explore40
    sdk.trace=sdk.trace35
    sdk.evidence=sdk.evidence34
    sdk.project=sdk.project33
    sdk.requirements=sdk.rules33
    sdk.workflow=sdk.delivery=sdk.physics=sdk.optimize=sdk.workflow33
    sys.modules["smater"]=sdk
_load_smater()
del _load_smater
"""

def install():
    import sys
    from types import ModuleType
    from . import smater_io,smater_eng,v2_checks,smater_docs,smater_reports
    sdk=ModuleType("smater")
    sdk.__version__="5.2.0"
    import hashlib
    smater_eng._revision=hashlib.sha256(Path(smater_eng.__file__).read_bytes()).hexdigest()
    from . import rpl,assurance32 as assurance
    from . import project33,rules33,workflow33,evidence34,trace35
    from . import studio,closure40,explore40,instruments
    from . import rlb,evidence43,extract52
    sdk.extract52=extract52
    from . import authority44
    sdk.authority44=authority44
    from . import documentation
    sdk.documentation=documentation
    sdk.evidence43=evidence43
    sdk.rlb=rlb
    sdk.studio=studio
    sdk.closure=closure40
    sdk.explore=explore40
    sdk.workers=instruments
    sdk.trace=trace35
    sdk.evidence=evidence34
    sdk.project=project33
    sdk.requirements=rules33
    sdk.workflow=sdk.delivery=sdk.physics=sdk.optimize=workflow33
    sdk.assurance=assurance
    sdk.rpl=rpl
    sdk.eng=sdk.opt=smater_eng
    sdk.io=smater_io
    sdk.verify=v2_checks
    sdk.docs=smater_docs
    sdk.reports=smater_reports
    sys.modules.update(smater=sdk,smater_io=smater_io,smater_eng=smater_eng)
    return sdk
