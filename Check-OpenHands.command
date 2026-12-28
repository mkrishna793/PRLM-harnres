#!/bin/zsh -f
set -eu
cd "${0:A:h}"
exec .venv/bin/python -B -m examples.openhands_v2 connect
