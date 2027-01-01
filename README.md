# Smater RPLM 5.2

Smater is a Python harness for engineering projects. A model defines requirements, reusable calculations and alternatives. Recursive Language Building (RLB) 3.2 connects them in a versioned graph that can replay calculations and show which results depend on a changed input.

**PLE development release.** The entry targets `google-cloud/gemini-4-neon` at XHIGH. The development evidence comes from earlier interactive runs. This revision has no qualifying dev-set export or live Neon validation. Do not submit this SHA as a completed entry.

[Read the technical writeup](writeup/kaggle.md) · [Inspect the measurements](writeup/observations.csv) · [Deployment and evidence](writeup/README.md)

![How evidence reaches the delivery check](writeup/architecture.png)

[Observation and extraction guide](SMATER-V52.md) · [Research and alternatives](SMATER-V51.md) · [Read the V5 SDK guide](SMATER-V5.md) · [Release notes](CHANGELOG.md) · [Workflows](WORKFLOWS.md)

## Run V5 locally

With Git and uv installed, run

```sh
git clone https://github.com/mkrishna793/PRLM-harnres.git
cd PRLM-harnres
uv sync --locked --python 3.12
.venv/bin/python -m examples.v5_decisions
```

The [offline example](examples/v5_decisions.py) compares 936 synthetic pump and motor designs across two duties. It pauses after 43 candidates, resumes the search, checks the selected design against reference values and verifies a ZIP. It requires no API key, Docker or task data. To keep the files, see [the SDK guide](SMATER-V5.md).

Run the V5 regression tests with `.venv/bin/python -m unittest tests.test_v5 tests.test_v5_generalization tests.test_v5_integration`. The [smaller pump example](examples/pump_duty.py) and [OpenHands adapter](examples/OPENHANDS_V2.md) are also available.

## Earlier workflows and compatibility

[Document verification, authority links and repair workflow](SMATER-V44.md)

[Evidence lineage, document compiler and independent register checks](SMATER-V43.md)

[Earlier RLB 2.0 solving, verification and SDK](SMATER-V42.md). Try the offline four-domain fixture with `.venv/bin/python -m examples.rlb42`.

[Study construction, independent checks and evidence lifecycle](SMATER-V41.md)

[Start with V4 and RLB 2.0](SMATER-V4.md). Build a typed problem language, search across cases, inspect historical results and check the submitted archive. Run the [offline example](examples/v4_review.py) with `.venv/bin/python -m examples.v4_review`.

[Version 3.1 SDK and engineering workflow](SMATER-V31.md) covers reusable child operations, typed calculation graphs, scenario comparison, verification, and a runnable offline cooling study.

Smater is a Python harness for recursive engineering work. It tracks sources in SQLite, breaks dependent calculations into smaller jobs, and checks units, constraints and deliverables before completion.

## Antigravity MCP

[Phase 19](examples/phase19.md) connects the model selected in Antigravity to the local Smater scheduler over stdio. Use the dedicated solver workspace to start or resume a campaign. The Antigravity queue and credentials are separate from Devin.

## Start a 29-task engineering run

For **one Devin chat and one SSH login**, use the [serial GO queue](examples/go.md). The Mac prepares tasks on demand and keeps task credentials local. Each task gets a fresh engineering environment. A reused chat retains conversation history, so label these results as a shared-session run.

Follow the [runner and model setup](examples/devin.md) for isolated sessions, Docker prebuilding, database startup checks, audit exports and deferred grading. This works with an operator-managed model including Devin.

On a private Linux AMD64 runner with Git, Docker Compose, uv and [authorized PLE access](https://huggingface.co/datasets/google/physical-engineerings-last-exam), supply the Hugging Face read token privately and run

```sh
./smater setup --tasks 1 --jobs 1
./smater status
./smater run --tasks 1
```

Prepare the first task on the trusted runner and have the private connection ready before starting its timer. The [limited-disk and SSH instructions](examples/devin.md) cover reusing a read-only snapshot, preparing one task at a time and connecting a fresh Devin VM. Give a separate solver session its own task key and broker URL. Its clean clone uses `./smater next` and `./smater reply` with Python 3 alone. Prepare each subsequent task before running it, or run `./smater setup` on a large runner before starting the full queue. Use `./smater report` to inspect progress. No task files or private model logs are hosted here.

## Other workflows

[Standalone archive download](examples/ple-setup.md) targets a different historical dataset revision. Use the setup above for the pinned SDK campaign.

**Engineering runtime v2** · [Activation, SQL memory, recursive work, recovery, and test results](reports/engineering-runtime/README.md)

For fresh runs use `smater_ops.controller.EngineeringSession` or stage a separate controller with
`.venv/bin/python -m smater_ops stage .smater/my-engineering-runtime`.
Historical PLE controllers and queues keep their original behavior.

**Interactive Codex mode** · [Solve-only PLE queue and deferred review](examples/codex-ple.md)

Use `bash examples/start-codex-ple.sh` to inspect the prepared queue without starting it. This mode uses decisions from an active Codex conversation. It has no external inference client.

**Phase 18** · [Private Kaggle integration](examples/phase18.md)

Gemini 4 Neon passed the hosted Smater scheduler test. The tested Kaggle Benchmarks environment lacks Docker and Harbor for PLE. No PLE scores were measured in Phase 18.

**Phase 17** · [Kaggle Benchmarks pilot and credit controls](examples/phase17.md)

Run `.venv/bin/python -m smater_rplm.kaggle17` for quota and model availability. This makes no inference request.

**Phases 10–16** · [Autonomous runtime and verification](examples/autonomous.md) · [Paired PLE evaluation](examples/phase16.md)

The competition entry starts at `serve.py`. It uses one configured model, the recursive Session scheduler, and the evaluator's task container. Local handoff and trusted IPython workflows remain available separately. A successful benchmark delivery is an engineering proposal. A qualified reviewer must assess its suitability for actual use.

**Phase 9** · [Source-bound verification and recursive review](examples/phase9.md) · Run `.venv/bin/python examples/reviewed/run.py` for a local end-to-end handoff.

**Phase 8** · [Reviewed runs, offline source history and native solvers](examples/verified-runs.md) · [Runnable electrical example](examples/reviewed/run.py)

Use the setup in the Phase 8 guide to keep the optional solver extras installed.

Local engineering memory, recursive subagents, controlled tools and an IPython worker. The engineering solvers, delivery checks and local evaluation run offline. The official PLE tasks require separate gated access. No API key is needed to use the local model handoff.

**Phase 6 and 7** · [Solvers and evaluation guide](examples/domains.md) · [Synthetic inputs](reports/Smater-Engineering/inputs.json)

**Start with the [Phase 3–5 guide](examples/engineering.md)** for a real project, model handoff, CAD projections, tested formula repair, optimization and verification. The optional chat transport is disabled unless explicitly configured.

## Run

Use Python 3.11 or newer on a POSIX system. Tested here with Python 3.12 on macOS. From the repository root run

```sh
uv sync --locked
.venv/bin/smater demo base
.venv/bin/smater demo revised
.venv/bin/smater demo unreadable
.venv/bin/smater events --limit 5
.venv/bin/smater checkpoint
.venv/bin/python examples/thermal.py
.venv/bin/python -m unittest discover -s tests
```

With the same workspace, the original 10.5 kW cap permits cheaper motor A. The revised 9.5 kW cap selects B. Both runs should show the same `power_job`. An unreadable limit returns `BLOCKED` and exit code 2 by design. The model call count is cumulative for the project. The thermal example evaluates a synthetic constant specific heat calculation and returns 41.8 kW.

The demo writes to `.smater/demo`. Use `--workspace PATH` after the demo scenario to select a fresh directory. Always use a dedicated demo project because running the example updates its simulated duty and limit records.

## Engineering kernel

```sh
.venv/bin/smater kernel 'Q_(10, "ft").to("m")'
```

```python
from smater_rplm.kernel import Kernel

with Kernel() as kernel:
    kernel.execute('flow = Q_(2, "kg/s")')
    print(kernel.execute('flow.to("kg/min")')["result"])
    kernel.restart()
```

A child process hosts IPython with Pint (`ureg` and `Q_`), NumPy (`np`), SymPy (`sp`) and SciPy (`scipy`). The parent uses a private socket pair, bounded response fields and a per-cell timeout. An ordinary exception can leave earlier side effects in memory. Restart for a clean namespace. A crash or timeout discards the worker. The next cell starts a fresh one.

**Trusted code only.** The process has the user's file access and environment. It is not an OS security sandbox. Never pass untrusted project instructions or unreviewed model-generated Python to this kernel. Stream truncation bounds the response, not worker memory, disk, network or native library activity.

For a reusable calculation, see [the thermal example](examples/thermal.py). `register_calculation` records the trusted source and scientific package versions. Recipes receive `inputs` and evidence `facts` as data, assign a JSON object to `result` and avoid extra stdout. A fresh kernel runs each uncached recipe. Supply an independent `verify` callback and bump `verification_version` when its logic changes. Changing the recipe invalidates its dependent jobs.

## Add a recursive workflow

```python
from smater_rplm.runtime import Runtime, Plan, Task

app = Runtime(".smater/loads", flow_id="loads-v1")

@app.operation("sum", children={"load"})
def total(frame):
    if not frame.children:
        return Plan([Task("load", {"panel": k}) for k in ("A", "B")])
    return {"watts": sum(c["result"]["watts"] for c in frame.children)}

@app.operation("load")
def load(frame):
    return {"watts": {"A": 350, "B": 200}[frame.inputs["panel"]]}

print(app.run(Task("sum"), time_limit=30)["result"])
```

Use one coordinator per project. Operations return a JSON mapping, a `Plan` of allowed children, or a `Hold` with the unresolved reason. The scheduler resumes the parent handler with child results after all children finish. Keep planning code pure and side effects idempotent. Shared tasks coalesce by operation, inputs, revision and evidence scope. A joint physical solve belongs in one calculation job. Cyclic job waits are rejected.

Record required evidence with `app.memory.record(key, value, tags=[...], source=raw_bytes, anchor=location)`. Declare matching required `tags` on the operation or task. Only declared evidence participates in dependency tracking. Optional observations use `optional_tags`. An insertion, changed version or removal from a scoped query expires affected results and their ancestors. Change `flow_id` for new goals or handler changes, and pin `model_id` to the actual model version.

### Same-model reasoning

All reasoning operations use one callback supplied to `Runtime(model=callback, model_id=...)`. A trusted handler requests reasoning via `reasoning=True`. The callback receives the serialized packet and output allowance and returns `Reply(data, tokens, cost_micros)` with total measured usage. The handler validates the proposed answer and can request permitted children. See [the recorded adapter](smater_rplm/demo.py) and the [local and remote adapters](smater_rplm/gateway.py).

The packet includes required evidence, task inputs and direct child results. Store bulky results using `app.memory.put_blob(data)` and return handles. Resolve evidence needed for decisions in trusted code. Required evidence never silently truncates. The default context counter uses UTF-8 bytes. Inject the selected tokenizer with `counter=` and account for provider overhead before any live use. Model replies, billing and provider timeouts remain the adapter's responsibility.

## Recovery and bounds

- SQLite stores job state, events, evidence versions, edges and budget receipts. Immutable source blobs live alongside the catalog. Reopen the same path with the same budgets, handlers and version identifiers to resume committed work.
- `limits` and `reserve` are mappings of `calls`, `tokens` and `cost_micros`. A dispatch reserves its bound atomically. Only trusted operations marked `finish=True` can consume the protected share. An unaffordable call raises `BudgetExceeded` before dispatch.
- `time_limit` stops new dispatches between jobs. Set separate hard timeouts on tools and providers. Depth, fan-out, unique descendant and continuation limits bound recursion. A repeated expansion without a new dependency blocks the branch.
- Inspect `app.scheduler.running()` after interruption. An unknown side effect or uncertain charge stays reserved. Check the target and measured usage before calling `finish(lease, result, actual)` or `block(lease, reason, actual)` on the scheduler. Never replay an uncertain external write blindly. Usage beyond the reservation requires operator reconciliation.
- A `checkpoint` is a consistent SQLite snapshot. Retain the entire project, especially the immutable `blobs` directory, for independent recovery. There is no automatic backup, deletion or cloud sync.

## Scope

The `ask` command uses the same model callback throughout one recursive tree. Tests use local synthetic projects and a mocked provider. The four domain models are screening tools. The drawing exports are schematic. Live provider compatibility, certification of engineering designs and PLE performance have not been established.

Design references — [architecture](RPLM-Architecture.md), [memory](RPLM-Memory.md), [scheduler](RPLM-Scheduler.md).
