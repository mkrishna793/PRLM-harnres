# One Devin chat for a serial Smater run

The trusted runner manages task order, preparation, individual task grants, execution and sealing. The model still supplies each decision. A connected chat can work through the queue after one GO message. You must have enough Devin quota and keep the Mac, Docker, the VM, and the SSH process running. A new SSH connection may require another login.

Each new task has a new Harbor world, mailbox, private attempt, evidence store and audit trail. All assignments use the same model conversation. Earlier messages, copied files or platform memory can persist on Devin. Treat this as a **shared-session run**. For benchmarks requiring separate model conversations, use the [fresh-session workflow](devin.md). Restrict the VM's other tools independently if you require enforced harness-only access.

## Operator on the trusted runner

Use an installed, clean checkout, the pinned SDK and a verified local copy or read-only mount of all 29 tasks. See [setup](devin.md). The queue does not fetch task files. Use the correct Docker context. The first command is read-only with respect to the benchmark.

```sh
./smater go --check
./smater go SESSION_ID --allow-builds
```

On a Mac using Colima, set `export DOCKER_CONTEXT=colima` first. To keep the Mac awake while connected, run `caffeinate -i ./smater go SESSION_ID --allow-builds`. Leave the lid open and power connected. Use only the session ID and approve SSH in your browser. The new connection replaces the need for a separate link and per-task key transfers. Do not run a second solver against the same assignment. A currently active single-task `./smater run --tasks 1 --model-label devin` on the default port can be adopted without resetting its timer. Keep that runner alive.

The new connection starts no work until the solver requests its next assignment. Wait for **Queue ready** after the VM has verified an authenticated round trip to the Mac. The credential-free launcher at `~/.smater-go/client` remains available after disconnect. The per-task grants stay on the Mac. A connection-specific token in an owner-only temporary directory authorizes the session to progress through this queue. Only an operator-approved VM should have this access.

If the connection drops, press Return in the same Mac Terminal and approve the new SSH login. If the process has exited, rerun the original command. From the VM, `python3 ~/.smater-go/client check` must return `link_ok`. This check cannot start a task. A disconnected launcher returns `link_offline`. Once connected, run `python3 ~/.smater-go/client next --full --wait 120` from the checkout to retrieve the outstanding decision before considering a reply. Never replay a reply blindly. Idle connections verify the broker every 15 seconds without requesting work.

- Without `--allow-builds`, only exact cached images are eligible. With that flag the runner can build missing images, which may require downloading layers. The pre-build check requires at least 20 GiB free on both host and Docker storage by default, configurable with `--min-free-gib`. The threshold cannot guarantee a build will fit. Unknown Docker space blocks a cold build. No automatic disk pruning.
- The queue checks local sources, probes the selected environment, runs one controller, waits for its outcome and advances on the next authenticated request. A failed probe, blocked build or unsuccessful attempt is recorded separately from sealed work. Never infer a score from a seal.
- Previous attempts are preserved. Reconnect after an interruption with the same command and reissue the next request. The queue can resume a live assignment. If a preparer is still active, let it finish before reconnecting. Previously unattempted tasks blocked by storage can be tried again on a later connection after fixing the blocker. An unsealed attempt needs operator review before any explicit retry.
- Private records stay in `.smater/devin/queues/<run>/events.jsonl` and the per-task attempts. Use `./smater report` for attempt information. Grading and judge calls are separate. Closing this connection stops new requests but does not cancel an already running controller or stop its deadline.

## Paste into the connected Devin session

Use a clean Smater checkout with the ordinary solver client. The launcher runs that client, so an existing compatible client checkout is sufficient. The following supplements the normal engineering instructions.

```text
GO. Continue the 29-task campaign in this same conversation. Use only
the Smater client from the repository root. Start with

python3 ~/.smater-go/client next --wait 120

For every decision send one JSON object through stdin to
python3 ~/.smater-go/client reply REQUEST_ID --then-next
using the actual ID and a quoted heredoc. Follow the frame's tool schemas.

Use work to track deliverables. Map sources and bind evidence before
calculating. Use reason or delegate for real subproblems. Use the engineering
kernels and controlled Python for computations. Independently check units,
constraints, output files and application changes. Finish only when verified.

Continue after each finish. On waiting, call next again with --wait 120.
On a changed task_number, discard earlier task assumptions and start fresh.
If a reply might have been lost, use next --full before deciding again.
Never replay a decision blindly. Stop on queue_done, queue_paused or an
unrecoverable connection issue. Report only status and task numbers.

Do not use native task tools, external models, independent shell work,
previous solutions, direct file or database access, grading or judges.
Never inspect credentials or print secrets. Do not publish task data.
```
