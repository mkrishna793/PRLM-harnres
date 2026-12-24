#!/bin/bash
# Local runner for a prepared queue. Without "start" this script only reports status.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
runner=(.venv/bin/python -m smater_rplm.codex_ple)
if [[ "$#" != 1 || "$1" != start ]]; then
    exec "${runner[@]}" status
fi
export DOCKER_CONTEXT=colima
export DOCKER_DEFAULT_PLATFORM=linux/amd64
mounted=0
booted=0
volume="$PWD/.smater/codex-input"
cleanup() {
    if [[ "$mounted" == 1 ]]; then
        hdiutil detach "$volume" || true
    fi
    if [[ "$booted" == 1 ]] && running="$(docker ps -q)" && [[ -z "$running" ]]; then
        colima stop || true
    fi
}
trap cleanup EXIT
# Exclude duplicate launchers during boot and teardown.
if ! mkdir .smater/codex29/.starting; then
    echo "Another launcher may still own this queue. Check status before recovery." >&2
    exit 1
fi
trap 'cleanup; rmdir .smater/codex29/.starting' EXIT
if ! docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
    colima start --activate=false
    booted=1
fi
if [[ ! -d "$volume/sdk-snapshot/tasks" ]]; then
    mkdir -p "$volume"
    hdiutil attach -readonly -nobrowse -mountpoint "$volume" "$PWD/.smater/kbench18/ple18.sparseimage"
    mounted=1
fi
"${runner[@]}" start
