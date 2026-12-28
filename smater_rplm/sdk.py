"""Install an identical, version-pinned module set into isolated Python namespaces.
No installation on the task image and no downloads during a task.
"""
import base64
from functools import lru_cache
import json
from pathlib import Path
import zlib

from . import __version__

@lru_cache(1)
def bundle():
    modules={key:Path(__file__).with_name(key+".py").read_text(encoding="utf8")
             for key in ("smater_io","smater_eng","v2_checks","smater_reports","smater_docs")}
    return base64.b64encode(zlib.compress(json.dumps(modules).encode(),9)).decode()

def bootstrap():
    return f"""import sys, types, json, zlib, base64
def _load_smater():
    sdk=types.ModuleType("smater")
    sdk.__version__={__version__!r}
    for name,source in json.loads(zlib.decompress(base64.b64decode({bundle()!r}))).items():
        m=types.ModuleType(name)
        exec(compile(source,"<"+name+">","exec"),m.__dict__)
        if name=="smater_eng":
            import hashlib
            m._revision=hashlib.sha256(source.encode()).hexdigest()
        sys.modules[name]=m
        setattr(sdk,dict(smater_eng='eng',smater_io='io',v2_checks='verify',smater_docs='docs',smater_reports='reports')[name],m)
    sdk.opt=sdk.eng
    sys.modules["smater"]=sdk
_load_smater()
del _load_smater
"""

def install():
    import sys
    from types import ModuleType
    from . import smater_io,smater_eng,v2_checks,smater_docs,smater_reports
    sdk=ModuleType("smater")
    sdk.__version__=__version__
    import hashlib
    smater_eng._revision=hashlib.sha256(Path(smater_eng.__file__).read_bytes()).hexdigest()
    sdk.eng=sdk.opt=smater_eng
    sdk.io=smater_io
    sdk.verify=v2_checks
    sdk.docs=smater_docs
    sdk.reports=smater_reports
    sys.modules.update(smater=sdk,smater_io=smater_io,smater_eng=smater_eng)
    return sdk
