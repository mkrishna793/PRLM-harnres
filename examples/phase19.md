# Smater MCP for Antigravity

The model in the client supplies decisions. The local stdio server exposes five Smater tools and runs no model inference itself. Project excerpts and selected images may reach your model provider. Use an account authorized for these data.

## Install the public server

From a trusted checkout, install the dependencies. The optional registration command writes a `smater-rplm` entry in the current user's MCP settings. It backs up an existing configuration before changing it and refuses to replace a conflicting registration.

```sh
uv sync --locked --python 3.12
.venv/bin/python -m examples.mcp_install
```

For Colima add `--docker-context colima`. To configure another stdio client manually, use the absolute path to the checkout's `smater` executable with the single argument `mcp`. Use only one registration for a campaign. Reload the client and request `smater_status` only. A fresh public server should report `idle`, harness and SDK `2.1.0`, `documents_version` of `2.2` and `grading` false. An idle server does not verify that task data or Docker images are ready.

**Private workspace policy.** The [gated agent instructions](antigravity-rules.md) require an additional operator-managed workspace wrapper with identity, prebuilt-task and tool-access checks. The installer's `--workspace` option copies those instructions into an empty workspace. It cannot install that enforcement layer. The plain server does not issue `workspace_gate` or `same_model` attestations. If your workspace requires them, use the provisioned wrapper and stop if the checks fail. Other client tools and filesystem access must be restricted separately by the operator.

## Prepare a private campaign

Follow the [runner guide](devin.md) for authorized dataset access, Docker, Harbor and the pinned SDK. Keep the source snapshot mounted read-only. Set the campaign name for operator commands so that they use the same workspace as the server.

```sh
export SMATER_CAMPAIGN=antigravity
./smater setup --tasks 1 --jobs 1 --snapshot /absolute/read-only/mount/tasks
./smater status
```

This prepares the first environment. Prepare subsequent environments before starting them. The controller checks the full inventory of 29 tasks. Cached images are the default. Only enable builds when the operator has approved them and adequate space is available.

## Decision loop

| Tool | When to call |
| --- | --- |
| `smater_status` | Inspect state and capabilities before any action |
| `smater_start` | Once for an authorized idle campaign, with `confirmation="GO"` and `allow_builds=false` |
| `smater_resume` | Reattach to an existing campaign from `resume_required` |
| `smater_next` | Obtain the current frame with `full=true` after attachment or lost context |
| `smater_decide` | Submit one structured decision for the outstanding `request_id` and inspect the returned frame |

The default state directory is `.smater/antigravity`. With `SMATER_PRIVATE_RUNTIME`, use the same absolute runtime root for preparation and the server. A reused IDE chat may retain prior model context even when each task has an isolated workspace.

## Recovery

- On `busy`, identify the existing owner. Close a duplicate client normally. Never remove a live lock file.
- On `queue_paused`, inspect the saved attempt, recovery receipts and pending request. Reconcile interrupted writes before resuming. Never resend a decision known to have been accepted.
- On `waiting`, wait for the current request. Disconnecting the client may leave the task clock running.
- On `queue_done`, review `SMATER_CAMPAIGN=antigravity ./smater report`. Sealed submissions still need separate evaluation.
