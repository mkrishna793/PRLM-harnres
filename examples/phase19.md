# Phase 19 — local Antigravity MCP

The model you select in Antigravity makes decisions. Smater executes approved jobs inside task environments. The private runner has no external inference client, SSH or grading endpoint in this workflow. Your model provider still receives the context and images needed to reason. Use only an authorized account and project. Provider usage limits and charges apply.

## Start

In the dedicated Smater-Solver workspace, select a model with tool and image support. Confirm **smater-rplm** is enabled under Plugins → Installed → MCP Servers. If the application was already open at installation, refresh the server or reopen the app. See [Antigravity MCP configuration](https://antigravity.google/docs/mcp/?tab=ide).

Tell the model:

> GO. Solve the 29 PLE tasks in order using only smater-rplm. Check status. If idle, use smater_start with confirmation GO and allow_builds true. If resuming, use smater_resume and fetch the outstanding request with smater_next full. Use only Smater child jobs and controlled tools. Continue until queue_done or a genuine blocker. Keep grading separate.

There are five tools. Status is read-only. Start arms a fresh campaign and cannot reset a previous attempt. Resume acquires the same private campaign. Next returns the current decision or advances the queue. Decide accepts a single outstanding ID and structured answer, then returns the next frame. Never resend a decision without first checking the pending frame.

The runner keeps separate worlds, private logs and memory under `.smater/antigravity`. On the Mac the local broker uses loopback port 8943. No task grants are exposed by MCP. When the IDE disconnects the running task's timer can continue. Resume in the same workspace and use full context. An idle campaign starts at 1 even if a separate Devin campaign attempted tasks previously. Task failures, blocked preparation and sealed submissions remain distinct. A sealed submission has no score until independent evaluation.

The workspace rules request exclusive Smater use. Other enabled tools and the account's shell privileges remain available to the IDE. For enforced exclusivity isolate the agent from runner files and credentials, disable its other tools and restrict outbound access. A shared chat may retain prior messages. Model identity and provider token billing are not independently measured by Smater.

## Installation on another private runner

Prepare the authorized pinned SDK, Harbor, Docker and local snapshot as described in [the runner guide](devin.md). Then from a clean checkout with Python 3.12 and uv:

```sh
uv sync --locked --python 3.12
export SMATER_CAMPAIGN=antigravity
./smater setup --tasks 1 --jobs 1 --snapshot /absolute/read-only/mount/tasks
./smater go --check
.venv/bin/python -m examples.mcp_install --workspace "$HOME/Documents/Smater-Solver"
```

For Colima start the VM and set `DOCKER_CONTEXT=colima` before setup. Add `--docker-context colima` to the installation command. The installer registers the absolute path of this checkout in the user's unified MCP configuration and backs up existing settings privately. Keep the authorized snapshot mounted read-only at the registered location and keep Docker running. A reboot can unmount the snapshot.

The default is cached images only. With explicit build permission, a missing image can trigger a Docker build if the host and Docker both have at least 20 GiB free. This is a preflight threshold, not a size guarantee. No automatic data or image deletion is performed. Preparation failures appear in the private queue records. Use `SMATER_CAMPAIGN=antigravity ./smater report` to review attempts separately. Do not run grading during the solve.
