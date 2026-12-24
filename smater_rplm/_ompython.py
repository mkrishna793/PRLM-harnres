"""Run the generated heater script in a private local OpenModelica session."""

import os
import sys


def main(omhome):
    # Keep the wrapper's log and rendezvous file in the solver's temporary folder.
    os.environ["TMPDIR"] = os.getcwd()
    from OMPython import OMCSessionLocal

    session = OMCSessionLocal(omhome=omhome, timeout=10)
    try:
        session.sendExpression('runScript("run.mos")', parsed=False)
    finally:
        session.sendExpression("quit()")


if __name__ == "__main__":
    main(sys.argv[1])
