# Smater RPLM 2.1

Smater is a Python harness for engineering projects that span drawings, specifications, calculations and deliverables. A language model selects the next action. Smater keeps the evidence, executes calculations, schedules child investigations and checks the files the model submits.

Use the SDK on its own, run a local workflow with a model callback, or connect an MCP client to an operator-managed task queue.

[**How the harness works**](docs/harness.md) · [**What changed in 2.1**](CHANGELOG.md) · [Engineering SDK](ENGINEERING-21.md) · [Document tools](DOCUMENTS-22.md) · [MCP setup](examples/phase19.md)

## Run a calculation locally

On macOS or Linux with Git and uv, run the following from a terminal. The first sync installs the locked dependencies. The examples run offline without an API key, Docker or benchmark data.

```sh
git clone https://github.com/mkrishna793/PRLM-harnres.git
cd PRLM-harnres
uv sync --locked --python 3.12
.venv/bin/python -m examples.pump_duty
```

The [pump example](examples/pump_duty.py) takes a flow of 20 L/s and a pressure rise of 180 kPa. At 75% pump efficiency and 90% motor efficiency, the fluid receives **3.60 kW** and the motor draws **5.33 kW**. A balanced 400 V supply at 0.8 power factor carries **9.62 A** per line. The example checks the result by reconstructing hydraulic power from line current.

```python
from smater_rplm import sdk

smater = sdk.install()
pump = smater.eng.drive_power(0.020, 180_000, 0.75, motor_efficiency=0.90)
kva = pump["input_W"] / (1000 * 0.80)
motor = smater.eng.three_phase(kva, 400, 0.80)
print(motor["line_A"])
```

## Watch memory and revision handling

```sh
.venv/bin/smater demo base
.venv/bin/smater demo revised
.venv/bin/smater demo unreadable
.venv/bin/smater events --limit 5
```

The demo stores a small project in `.smater/demo`. Tightening the power limit changes the selected motor. An unreadable requirement should block a conclusion. Inspect the events to see what the scheduler reused. The [workflow examples](WORKFLOWS.md) cover the persistent IPython kernel, custom operations and model callbacks.

## How a project moves through Smater

| Stage | Model responsibility | What the harness records or checks |
| --- | --- | --- |
| Discover | Identify the governing sources and conflicting revisions | File inventory, indexed passages, drawing text and page references |
| Plan | Define work, assumptions and required outputs | Work dependencies, child assignments, memory and budgets |
| Calculate | Choose a physical model, units and applicability | Named calculation stages, tests and input dependencies |
| Build | Generate the requested files at the collector paths | Artifact hashes, schema checks, declared joins and citation matches |
| Challenge | Reopen the actual output and challenge its assumptions | Reviewer evidence, coverage, discrepancies and repair requests |
| Finish | Resolve open work and submit the final version | A sealed attempt or an explicit blocker. Grading runs separately |

[Follow a result from source to delivery](docs/harness.md) for the differences between a calculation check, a reviewer verdict and a benchmark score.

## Choose a workflow

| Goal | Start here |
| --- | --- |
| Build an engineering calculation or model integration | [Python workflows](WORKFLOWS.md) and [SDK and controller reference](SMATER-V2.md) |
| Couple mechanical, electrical, civil or structural calculations | [Engineering graphs, evidence and cross-file checks](ENGINEERING-21.md) |
| Read drawings and documents, build reports or validate schedules | [Document tools 2.2](DOCUMENTS-22.md) |
| Run a local model handoff and independent review | [Reviewed engineering example](examples/verified-runs.md) |
| Connect an IDE via the five stdio MCP tools | [MCP installation and recovery](examples/phase19.md) |
| Prepare a private Physical-Engineering's Last Exam (PLE) runner | [Operator setup, Docker, audit and deferred evaluation](examples/devin.md) |
| Explore other integrations | [Workflow index](WORKFLOWS.md) and [experimental OpenHands adapter](examples/OPENHANDS_V2.md) |

## Test the checkout

```sh
.venv/bin/python -m unittest tests.test_release21
.venv/bin/python -m unittest discover -s tests
```

The full suite uses temporary workspaces, subprocesses and local sockets. Some integration tests require optional engines. See [optional engines](docs/harness.md#optional-engines) for installation and discovery.

## Scope and privacy

The package and SDK are **2.1.0**. The engineering features report **2.1**, the document subsystem reports **2.2**, and the decision transport remains V2. Keep a running campaign on the code it started with.

The repository includes the source, tests and synthetic examples. Operators provide their own models, authorized datasets, task images, private workspace policies and credentials. A connected model may receive project passages and images. Keep sensitive inputs and runtime directories private.

Passing a test verifies a specific check. A model can still miss a controlling requirement or choose the wrong physical assumptions. Engineering decisions need qualified review.
