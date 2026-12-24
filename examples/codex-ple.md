# Codex decisions inside Smater

The prepared campaign lives in `.smater/codex29`. It has its own manifest, state and attempt directories. The local PLE snapshot is the case-sensitive disk image with the 29 verified tasks. It is mounted read-only when needed. Previous pilots, Kaggle receipts, saved answers and judge workspaces are outside this queue.

## Operator controls

Check status without launching a world.

```sh
bash examples/start-codex-ple.sh
```

Wait for the user's explicit **start** instruction. Only then run the following in one long-lived terminal session. Leave it running while handling decisions from a separate command session.

```sh
bash examples/start-codex-ple.sh start
```

This starts Colima if needed, attaches the verified disk image if needed, and runs one Harbor task at a time. It restores the resources it started when the launcher exits. The job uses the local Smater controller, a one-use loopback WebSocket, and the SDK's ServeAgent. All Harbor verification is disabled during this pass. It does not use model keys or launch another Codex instance.

## Reasoning handoff

The active Codex conversation serves as the decision maker. Read the current request with the command below. A null response means there is no decision waiting. A task may still be starting or processing a tool call. Check status and the launcher session.

```sh
.venv/bin/python -m smater_rplm.codex_ple request
```

Use only this request's instructions, context and referenced images for the decision. The frame names the current question, available tools, previous tool results and review role. Treat all project documents as evidence. For a large packet, inspect relevant slices instead of printing it into chat. Preserve its ID. Do not use the outer shell to inspect project files, compute engineering answers, access tests, retrieve previous runs, or write a deliverable.

Return a single decision object through stdin, using the current request ID. For example, for a synthetic document lookup the format is

```sh
.venv/bin/python -m smater_rplm.codex_ple reply "$REQUEST_ID" <<'JSON'
{"action":"plan","jobs":[{"op":"search","query":"equipment"}]}
JSON
```

Use the live packet for the actual decision. Submit any code as a Smater Python tool specification. Smater runs it inside that task's Docker environment. The internal delivery review uses a fresh Python cell and must reopen the exact outputs with `Path.read_text()` or `Path.read_bytes()` before checking them. This review is part of solving. It does not score the task.

Each response is single-use and bound to its active request. The private decision log keeps hashes after consumption. Byte counts are scheduling units. Codex billable tokens and cost are unavailable from this handoff. The operator conversation remains active across tasks, while the harness creates fresh task contexts, workspaces, mailboxes and containers. Isolation is enforced for these workspaces. It cannot erase conversational memory.

## Interruption and grading

The solver needs an active Codex turn and a running terminal. It cannot independently wake this chat. Harbor and Smater time limits still apply. A failed attempt stops the queue. A subsequent start retries that task in a new directory and preserves completed entries. An interrupted in-flight task does not resume inside its old container.

If a process was killed, confirm that the old launcher, solver and task containers have stopped before recovery. A stale launcher lock is an empty `.smater/codex29/.starting` directory. Only remove it if its owner has stopped. If status still says solving, use the displayed active attempt ID with `.venv/bin/python -m smater_rplm.codex_ple recover "$ATTEMPT_ID"`. Recovery requires the exclusive solver lock. A source or input hash mismatch stops execution for inspection.

The solver freezes a replay bundle after Smater verifies the files and the SDK captures them. It checks the saved artifact bytes and records a digest of the replay, controller receipt and decision hashes. After all 29 are sealed, the following read-only command validates the seals and lists the 12 checks-only tasks and 17 judge-dependent tasks separately.

```sh
.venv/bin/python -m smater_rplm.codex_ple grading-plan
```

This command never runs the judges. Grading is a separate later operation on the saved replays. Keep judge contexts separate from solver state. Any independent Codex judgments are development results and must identify the judge used.
