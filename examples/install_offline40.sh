#!/bin/sh
# Provision a shared operator-owned numerical worker. Does not touch campaigns.
set -eu
umask 077
cd "$(dirname "$0")/.."
case "$#" in 0|1) ;; *) echo "Use --check, --offline or --provision" >&2; exit 2;; esac
action="--check"
if [ "$#" = 1 ]; then action="$1"; fi
if [ "$(uname -sm)" != 'Darwin arm64' ]; then
    echo 'The pinned native worker requires Apple Silicon macOS.' >&2
    exit 2
fi
target="$HOME/.smater/workers/v4"
export SMATER_ENGINE_PYTHON="$target/bin/python"
export PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -B -c 'import sys; assert sys.version_info[:2]==(3,12), "Use CPython 3.12 for the locked worker"'
case "$action" in
    --offline|--provision)
        if [ -e "$target" ] || [ -L "$target" ]; then
            echo 'Existing worker preserved. Run --check.' >&2
            exit 2
        fi
        if [ "$action" = '--offline' ]; then export UV_OFFLINE=1; fi
        export CFLAGS="-DPyInt_FromLong=PyLong_FromLong"
        export CMAKE_GENERATOR=Ninja CMAKE_POLICY_VERSION_MINIMUM=3.5 SKBUILD_CMAKE_ARGS="-GNinja"
        uv venv "$target" --python .venv/bin/python
        uv pip sync --no-binary swmm-toolkit --python "$target" engine-v4-macos-arm64.lock
        ;;
    --check) ;;
    *) echo 'Use --check, --offline or --provision' >&2; exit 2 ;;
esac
"$target/bin/python" -IB - <<'PY'
from importlib.metadata import version
from pathlib import Path
for line in Path('engine-v4-macos-arm64.lock').read_text().splitlines():
    name,want=line.split('==')
    if version(name)!=want:
        raise SystemExit('Version mismatch for '+name)
PY
export SMATER_TEST_PACK=yes
.venv/bin/python -B -m unittest tests.test_offline40 tests.test_studio_session
