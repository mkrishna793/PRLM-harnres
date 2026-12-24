"""Reusable trusted Python recipes with versioned dependencies and fresh kernels."""
import json
import platform
from importlib.metadata import version

from .db import canonical
from .kernel import Kernel
from .runtime import Hold


def register_calculation(runtime, name, code, *, verify=None, timeout=20, max_chars=16384,
                         verification_version="1"):
    """Install trusted Python source. It must assign a JSON object to result.

    Changes in the source, verification version or scientific environment expire
    previously calculated quantities and all dependent decisions.
    """
    if name in runtime._ops:
        raise ValueError(f"operation already registered: {name}")
    key = f"recipe:{name}"
    environment = {n:version(n) for n in ("IPython","numpy","scipy","sympy","pint")}
    environment["python"] = platform.python_version()
    recipe = runtime.memory.record(
        key, {"environment":environment, "verification":verification_version},
        tags=[key], source=code.encode(), anchor=f"registered {name}",
    )

    @runtime.operation(name, tags=[key])
    def calculate(frame):
        if frame.evidence[key]["version"] != recipe:
            return Hold("registered calculation version changed")
        # Values, including strings containing arbitrary project text, stay data.
        facts = {k:v["value"] for k,v in frame.evidence.items() if k != key}
        payload = canonical([frame.inputs, facts])
        session = ("import json\ninputs, facts = json.loads(" + repr(payload) + ")\n"
                   + code + "\nprint(json.dumps(result, allow_nan=False))")
        with Kernel() as worker:
            response = worker.execute(session, timeout=timeout, max_chars=max_chars)
        if response["status"] != "ok" or response["truncated"]:
            return Hold(response["error"] or "missing or truncated kernel result")
        result = json.loads(response["stdout"])
        if not isinstance(result, dict):
            return Hold("calculation must produce one JSON object")
        if verify is not None and not verify(frame, result):
            return Hold(f"{name} failed its independent check")
        return result
