"""Private IPython worker. The parent owns process lifetime and deadlines."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import socket
import sys


class _CappedText(StringIO):
    """Discard excess printed text as it arrives while preserving write counts."""

    def __init__(self, limit):
        super().__init__()
        self.limit = limit
        self.truncated = False

    def write(self, text):
        room = max(0, self.limit - self.tell())
        self.truncated |= len(text) > room
        super().write(text[:room])
        return len(text)


def _shell():
    from IPython.core.interactiveshell import InteractiveShell
    from traitlets.config import Config
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from smater_rplm.sdk import install
    install()
    from smater_rplm import workbench as eng
    import numpy as np
    import pint
    import scipy
    import sympy as sp

    cfg = Config()
    cfg.HistoryManager.enabled = False
    cfg.InteractiveShell.cache_size = 0
    cfg.InteractiveShell.colors = "nocolor"
    shell = InteractiveShell.instance(config=cfg)
    ureg = pint.UnitRegistry()
    shell.push(dict(ureg=ureg, Q_=ureg.Quantity, np=np, sp=sp, scipy=scipy, eng=eng))
    # Keep interactive display separate from explicit print() output.
    shell.display_formatter.active_types = ["text/plain"]
    shell.displayhook.write_output_prompt = lambda: None
    shell.showtraceback = shell.showsyntaxerror = lambda *args, **kwargs: None
    return shell


def _run(shell, code, max_chars):
    stdout, stderr, result, error = (_CappedText(max_chars) for _ in range(4))

    def display(data, metadata=None):
        result.write(data.get("text/plain", ""))

    shell.displayhook.write_format_data = display
    with redirect_stdout(stdout), redirect_stderr(stderr):
        executed = shell.run_cell(code, store_history=False)
        exc = executed.error_before_exec or executed.error_in_exec
        if exc is not None:
            error.write(f"{type(exc).__name__}: {exc}")
    return {
        "status": "error" if exc is not None else "ok",
        "stdout": stdout.getvalue(), "stderr": stderr.getvalue(),
        "result": result.getvalue(), "error": error.getvalue(),
        "truncated": any(s.truncated for s in (stdout, stderr, result, error)),
    }


def main(fd):
    shell = None
    with socket.socket(fileno=fd) as channel, channel.makefile("rb") as stream:
        channel.set_inheritable(False)
        for line in stream:
            request = json.loads(line)
            try:
                if shell is None:
                    shell = _shell()
                reply = _run(shell, **request)
            except BaseException as exc:
                message = f"{type(exc).__name__}: {exc}"
                limit = request["max_chars"]
                reply = {"status": "crashed", "stdout": "", "stderr": "", "result": "",
                         "error": message[:limit], "truncated": len(message) > limit}
            channel.sendall(json.dumps(reply).encode() + b"\n")
            if reply["status"] == "crashed":
                return


if __name__ == "__main__":
    main(int(sys.argv[1]))
