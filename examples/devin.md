# Running the 29 PLE development tasks with Smater

For a single persistent Devin chat, see the [automatic GO queue](go.md). The instructions below use a fresh model session for every task.

This workflow works with an operator-managed model session, including Devin. Smater does not create model accounts, launch Devin, collect provider credentials or start judging automatically. A reasoning model must answer the decision requests during each solve.

## 1. Prepare one trusted runner

Choose a private persistent Linux AMD64 host with Git, [uv](https://docs.astral.sh/uv/), Docker Engine and Compose v2, case-sensitive storage and plenty of Docker space. Check `docker system df` and free space on the Docker volume. Budget hundreds of GB for large environments, build layers and concurrent trials. Startup probes can need considerable extra room while unpacking layers.

Use an authorized Hugging Face account after accepting the [official PLE access conditions](https://huggingface.co/datasets/google/physical-engineerings-last-exam). Supply its read token via a private runner secret named `HF_TOKEN` or use `hf auth login`. Never put this token in the model session.

```sh
git clone https://github.com/mkrishna793/PRLM-harnres.git
cd PRLM-harnres
./smater setup --jobs 2
./smater status
```

Setup installs the locked harness, checks out the [pinned SDK](https://github.com/google-research/ple/tree/5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2), provisions Harbor 0.20.0 and fetches the official task revision `b3857a3fea39a695e18f845d4a88f29442e96e75`. It checks every task against the SDK manifest. This revision differs from the older standalone download example. If you already have a matching authorized snapshot, use `./smater setup --snapshot /private/path/to/tasks` on the first install. Original files remain untouched.

For each selected task the runner builds or reuses the content-addressed image, then starts a temporary Harbor world, runs the declared startup checks and a minimal command, and tears it down. Grading is disabled. The command succeeds only if all selected receipts match the current images. The default selection is all 29. `probed` in status means the last probe succeeded. Run checks the current image ID and task hash again. A change blocks dispatch. Rerun `./smater prepare --jobs 2` to refresh health receipts after a fix or a Docker reset. It reuses matching images. No registry upload occurs.

### Limited disk or an existing private snapshot

Only the **trusted runner** uses setup. For an initial pilot choose one of these commands.

```sh
# New authorized runner with room for a single task and its Docker build
./smater setup --tasks 1 --jobs 1
# OR existing runner with an installed SDK, Harbor and cached task image
./smater prepare --tasks 1 --jobs 1 --cached-only --snapshot /private/mount/tasks
```

The first option downloads missing task files with one Hugging Face worker. Preserve partial downloads and wait for the indicated reset after an HTTP 429. An authorized snapshot on a read-only mount is registered by absolute path under private runner state. Keep it mounted read-only, including for replay. A writable source must be passed again for each new selection and is copied into case-sensitive private storage. The cached-only option skips SDK installation, Hugging Face, image builds and optional compatibility layers. It still runs a disposable health probe. Check free space before each new image. A single task can still exceed available space. Nothing automatically evicts cached images or saved attempts.

After task 1, use `./smater prepare --tasks 2 --jobs 1 --cached-only` and then `./smater run --tasks 2` with a fresh connected solver. Omit `--cached-only` on the trusted runner only when a build or download is intended. Keep the same Docker context throughout.

Database seeds and startup scripts stay with their original task. Each new world starts fresh. A successful probe establishes container startup and declared health checks, not every table or application workflow. For a preloaded OpenProject cluster missing compatible PostgreSQL binaries, an operator can optionally supply `SMATER_PG_USR` and `SMATER_PG_DIGEST` for a separately verified private AMD64 bundle containing `lib/postgresql/<major>` and `share/postgresql/<major>`. See [the digest implementation](../smater_ops/postgres.py). This opt-in layer checks the cluster major, supplies the binaries and service access, and marks the result as a compatibility run. It never migrates the seed. Keep such results separate from unmodified official runs. Other incompatible environments stay blocked. Check private `.smater/devin/logs/` for errors.

## 2. Start solving on the runner

Keep the runner shell, Docker socket, upstream checkout, credentials, database, audit files and evaluation paths inaccessible to the solver. Use a separate VM or unprivileged isolated session with a clean clone and only the assigned capability. Set the model platform's own permissions to restrict other tools, outbound access and cross-session memory. Git cannot restrict an agent that has administrative access to the same runner.

```sh
./smater run --tasks 1 --model-label operator-pilot
# After the pilot, continue remaining tasks in order
./smater run --model-label operator-run
```

The command stays running. Each attempt prints a private path to `grant.json` and `instructions.txt`. It starts one timed disposable world per slot. Have the solver ready. Use `--jobs 2` only when two independent model sessions and sufficient resources are available. The default is serial. A selected pilot needs only that task's successful probe. An unfiltered run checks all 29. To retry an inspected failed attempt in a fresh world use `./smater run --tasks 8 --retry`. Sealed results are never overwritten. Inspect external side effects and clean up orphaned containers before a retry after host failure.

The broker binds only to `127.0.0.1:8938` on the runner. For a remote solver use your private HTTPS reverse proxy or a restricted loopback tunnel. Forward only POST /next and /reply. Preserve the Authorization header and disable request, header and response logging. Do not expose Docker or give the solver runner shell access. A private tunnel can set the client URL to `http://127.0.0.1:8938`. Other hosts require HTTPS.

### Optional Devin SSH connection

Before starting a timed task, create a **fresh** solver VM with no runner secrets, dataset, Docker access to the runner or previous tasks. Use the [Devin SSH gateway](https://docs.devin.ai/cli/ssh) if your account allows non-interactive SSH commands and Python 3 on that VM. On the trusted runner in a separate terminal run

```sh
./smater link SESSION_ID
```

Replace SESSION_ID with the session ID alone. Verify the SSH host and approve the login for that session if prompted. Wait for `Private link ready` before running a task. If the gateway or policy blocks the command, keep the solve stopped and use an approved private tunnel. This helper streams only authenticated Smater requests over SSH standard input and output. It uses loopback on both sides, with no SSH agent forwarding, public listener or reverse port forwarding. It does not create grants, copy credentials, start a solve or configure Devin. It requires the default broker port 8938. Leave it open for one task only, then stop it with Ctrl-C. Keep only one active assignment per link.

Set `SMATER_URL=http://127.0.0.1:8938` on the isolated solver. Start the timed runner command in the other terminal only once the solver is ready to receive its task key. Provide the live grant privately as below. A local link test exercises both HTTP endpoints over pipes. Live SSH availability depends on your Devin account and session.

## 3. Give one fresh model session a single task

Inject `SMATER_URL` and the current grant's `SMATER_TASK_KEY` through your session secret manager. Give the model the corresponding `instructions.txt`. Use a fresh session and grant for each task. No provider API key or installation of Docker, Python packages, or PLE data is needed on this side. The client requires Bash and Python 3.11+. Clone and check out the exact commit listed in the assignment.

```sh
git clone https://github.com/mkrishna793/PRLM-harnres.git
cd PRLM-harnres
./smater next --wait 120
```

Return a JSON decision on stdin using the request ID from the current frame. An illustrative inspection request follows.

```sh
./smater reply "$REQUEST_ID" --then-next <<'JSON'
{"action":"plan","jobs":[{"op":"source_map","limit":5}]}
JSON
```

Continue until the terminal state. If a response is lost, use `./smater next --full` to inspect the current request before any retry. The first frame contains the instruction set. Later frames omit unchanged instructions. Only Smater accepts work, evidence, calculation, Python, review, and finish actions. The broker accepts no task selector, direct file, shell or SQL request. Model-proposed code executes through the isolated task adapter. Previews stay in the private solver home. A task grant stops accepting decisions at termination and expires when its broker process ends.

Use `work` for a requirements list and dependencies. Use `delegate` or `reason` for scoped reasoning children inside the scheduler. Children use the same model transport with separate frames. They do not spawn external accounts. Bind sources, use the engineering kernels, check constraints, inspect output files and read back application effects. Registered obligations block incomplete releases. A missing requirement in the plan or an inaccurate engineering assumption can still lead to an incorrect proposal.

## 4. Keep a private record and hand off scoring

```sh
./smater report
./smater export .smater/handoff
# Only if explicitly exporting fewer than 29, use a fresh destination
./smater export .smater/partial --partial
```

The report covers all attempt directories including failures. The export verifies sealed records and copies separate `audit/`, `manifest.json` and `replay/` trees. Each task's private audit includes observable model requests and replies, parent/child job edges, archived tool inputs and results, test events, prompts, image previews, timestamps and byte usage. Some large tool content remains referenced in the private workspace. These records exclude hidden model reasoning and unrelated activity on the model platform. Unavailable token and cost fields remain null. Preserve these private records on encrypted storage under the authorized operator's control. Do not upload or redistribute the bundle. Hashes detect accidental edits, and are not externally signed attestations.

The evaluator needs only the private manifest and replay, with the same authorized task snapshot and pinned SDK. Each replay carries the SDK's captured files, deletion list and final message. A replay is not a full database snapshot. The grading command stages a separate copy with no solver audit directory. Configure a judge only on the evaluator, following the [SDK instructions](https://github.com/google-research/ple/blob/5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2/eval/README.md). A full run needs a judge for 17 tasks. Its private environment file typically sets `JUDGE_BASE_URL`, `JUDGE_API_KEY` and `JUDGE_MODEL`.

```sh
./smater grade .smater/handoff --out .smater/grades --judge-env /private/judge.env
```

Grading can incur judge charges. It invokes SDK replay in fresh environments and writes `scores.json` checkpoints without invoking the solver again. Unmeasured tasks stay separate from zero scores. Verifier images may still require builds.

## Local rehearsal

After installing the runner dependencies, run `./smater smoke`. This creates a synthetic electrical task, exercises Harbor, the broker, the staged engineering controller, evidence binding, a calculation, remote Python, a separate review, file capture and export verification. Scripted decisions replace model inference. This rehearsal does not grade a PLE task or measure real model performance.
