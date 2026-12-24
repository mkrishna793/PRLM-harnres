# Smater RPLM · Reviewed engineering runs

Phase 9 adds [source binding, document review and a blind verifier](phase9.md) to built-in assurance checks. Existing completed runs retain their original evidence and cannot be upgraded by relabeling them.

## Quick start

Run from the repository root. The example uses deterministic decisions to drive the actual local handoff, so it needs no API key. The demo calculates two branch currents from the project input and checks the saved output independently in a second IPython process.

```sh
export SMATER_SOLVER_PREFIX="$PWD/.smater/engines"
.venv/bin/python examples/reviewed/run.py
.venv/bin/smater engines
.venv/bin/smater assure electrical --example
.venv/bin/smater simulate calculix --example --model thermal_bar
.venv/bin/smater simulate openmdao --example --model electrothermal
.venv/bin/smater simulate build123d --example --step-out /tmp/smater-part.step
```

Expected demo output is 2 A and 3 A in the two branches, 5 A total at 24 V and 120 W. The source limit is 6 A. Changing the input limit to 4 A in a separate copy should block release. The demo discards its temporary workspace. The STEP command requires an unused file path.

Use `--template` in place of `--example` to see synthetic inputs. Change the data and run with `--spec my-inputs.json`. Templates and engine probes provide no project verification. The IPython namespace exposes `eng.engine({"engine":"calculix","inputs":inputs})` and `eng.assure(spec)`. The controlled model protocol accepts structured operations only.

## Local operator and model roles

The model can choose tools, request a smaller reasoning task, propose a formula under tests and select a registered recipe. An operator reviews and supplies the Python builder and validator outside the project and private workspace. Both are trusted programs with local file access. Never approve scripts supplied by a project merely because their hashes match.

```sh
.venv/bin/smater ask examples/reviewed/input "Check the source power and current limit" \
  --workspace .smater/local-dc --contract examples/reviewed/contract.json \
  --context-bytes 28000 --require electrical
```

The initial call emits a pending request. Use the same command with `--reply decision.json` for each decision, preserving all options. Each response contains the current request ID and a decision. For example

```json
{"id":"<pending id>","answer":{"action":"plan","jobs":[{"op":"search","query":"design"}]}}
```

1. Read the project goal, inventory and source references. Use `coverage(offset,limit)` to identify incomplete extraction and files requiring manual inspection. Keep paging while `next_offset` exists. Use `read`, `atlas`, `focus`, `crop`, `cad` and `view` as appropriate.
2. Record a critical quote with `pin(ref,label,domain,offset,limit)`. Source excerpts are exact, up to 384 characters per pin. Delegated reasoning inherits these pins. Cite the pinned refs on every finish. Use `goal(offset)` for long instructions and `recall(job,offset)` to revisit a direct child result or archived image.
3. Use `schema(domain)` for a synthetic format and `assure(spec,refs)` to check actual quantities. Repeat `--require` for multiple domains. Failed custom `verify` rules require a successful recheck with the same rule set. A failed domain check requires a correction for the same domain and source set.
4. For the example, plan `{"op":"reviewed","name":"parallel","refs":["<all relevant source refs>"]}`. A successful result includes the release digest. Finish with `{"action":"finish","refs":["<ref>"],"answer":"...","release":"<digest>"}`. Include all six design refs from the search in the recipe and the finish. The first finish schedules an audit. The verifier searches the project independently and sends its own specification. After the audit passes, repeat the original finish. The runnable [demo](reviewed/run.py) shows the full sequence.
5. Publish the exact artifacts with the completed job ID

```sh
.venv/bin/smater release examples/reviewed/input --workspace .smater/local-dc \
  --contract examples/reviewed/contract.json --job JOB_ID --out ./dc-release
```

`PROPOSED` marks an ordinary response. `CHECKED` means the configured checks passed. A reviewed release additionally binds the exact output bytes to the input revision, contract and verification record. An observed source ref alone cannot prove that the model used the right number. The validator must independently derive requirements from the original project, read the resulting files and check the relevant quantities. Arbitrary free text in an answer is outside the release proof.

## Contracts and PLE

Use [the contract](reviewed/contract.json) as a starting point. Each named builder and the separate validator has a SHA-256 pin. A script change requires fresh review and updated pins. In both processes `ROOT` is the project directory and `OUT` is a fresh output directory shared by the pair. The validator defines

- `CHECKS`, a mapping from every declared domain to a full assurance specification. A custom model can instead declare fixed unit-aware `rules` in the contract and supply `quantities` from the validator.
- `REVIEW`, a mapping from every project-relative path to a nonempty account of how the file was used or why it was excluded. This checks coverage of the inventory. The accuracy of those dispositions still depends on the validator.

The release gate rejects unreadable or skipped files, missing review entries, failed or unknown checks, stale project revisions, unexpected files, changed scripts and output corruption. The local format permits up to 16 plain output names, each at most 32 MB. ZIP files receive additional integrity and member checks. Use `--contract` only in local handoff mode.

`smater ple-serve --workspace WORK --contract FILE` serves a local evaluator session. The bridge mirrors visible regular files under `filesystem/` or `app/files/` relative to the local project root. Adapt contract paths accordingly. On finish supply `exports` mapping each new remote output path explicitly requested in the task to the corresponding approved filename. Every approved file must be mapped exactly once. The bridge rereads each file after transfer. It allows 10 MB per file, 2,000 input files and 256 MB total input by default. Remote writes are sequential. A failure can leave an earlier file on the evaluator side. Local tests use a simulated evaluator. A new project still needs a suitable contract and validation logic. The evaluator must route audit packets to an independent same-model context.

## Memory and context

The private workspace retains original bounded source bytes and earlier revisions by digest. This includes unsupported files. Archive storage grows with distinct file content, and may contain confidential data. Protect it as carefully as the inputs. History begins with the first archive-enabled scan. Symlinks, unreadable content and files above the scan limit (256 MiB by default) cannot be recovered. Do not reuse a workspace across unrelated projects.

```sh
.venv/bin/smater history examples/reviewed/input design.json --workspace .smater/local-dc
.venv/bin/smater history examples/reviewed/input design.json --workspace .smater/local-dc \
  --digest SHA256 --out /tmp/design-prior.json
```

Historical reads verify the source path, size and digest. They never substitute for current project evidence. The model sees a bounded projection with recall handles, recent results and pinned facts. If mandatory evidence cannot fit, the run blocks. The context setting is a UTF-8 byte budget with a separate response reservation and estimated image overhead. It is not a tokenizer. `smater events --workspace WORK` includes `model.exchange` records with request and response bytes, omitted entries, reported usage and cost. Local handoff accounting uses byte estimates and zero provider charges. Actual model billing cannot be inferred from these numbers.

## Engineering scope

| Domain | Mandatory model | Independent checks |
| --- | --- | --- |
| Electrical | `dc_parallel` | Ohm's law, current and power balance, source limit |
| Mechanical | `steady_pump` | Flow, pressure rise, hydraulic and shaft power, efficiency |
| Civil | `detention` | Constant inflow and outflow, storage balance and capacity |
| Structural | `simple_beam` | Reactions, equilibrium and bending for a point load |

Each model enforces units, explicit simplifying assumptions and its own physical bounds. Unsupported assumptions or incomplete inputs produce an unresolved check. These screening models cannot certify an arbitrary design or regulatory compliance.

| Engine ID | Bounded operation |
| --- | --- |
| `build123d` | Boxes, cylinders, CSG, fillets, measured volume and bounds, STEP round trip in an isolated native process |
| `calculix` | Axial bar and `thermal_bar` with free expansion and restrained stress checks |
| `code_aster`, `pymapdl` | Axial bar with displacement readback, subject to local solver availability |
| `pyspice`, `xyce` | `rc_step`, `rc_ac` and `divider_dc` compared with analytical solutions |
| `openmodelica` | Generated electrothermal heater and time-series verification using local `omc` or OMPython |
| `openmdao` | Minimum mass beam and coupled `electrothermal` conductor sizing |
| `pyoptsparse` | SLSQP sizing with the beam model |
| `pymoto` | Normalized density topology optimization |

OpenModelica defaults to the CLI. Select `"transport":"ompython"` inside a heater input JSON to use an isolated OMPython session. It requires local ZeroMQ sockets. The live wrapper test uses `SMATER_TEST_OMPYTHON=1` on a system that permits them.

Unavailable engines report `UNKNOWN`. Probe detection alone does not imply successful simulation. Examples use bounded inputs with units encoded in field names or explicit unit fields. Only declared model checks are included in a release. Solver use during exploration does not automatically verify exported work.

## Recreate the optional environment

For a new Python 3.12 checkout with uv, the tested Python extras are installed with

```sh
uv sync --locked --extra cad --extra circuits --extra optimization --extra modelica
```

A plain `uv sync` can remove optional packages. This Mac uses Homebrew ngspice and a separate local solver prefix for the remaining native packages. To recreate it on a compatible machine with Homebrew and micromamba installed

```sh
brew install ngspice
micromamba --no-rc -r "$PWD/.smater/eng-mamba" create -y -p "$PWD/.smater/engines" \
  -c conda-forge python=3.12 pyoptsparse calculix openmodelica-omc
export SMATER_SOLVER_PREFIX="$PWD/.smater/engines"
```

Set the absolute prefix only to a trusted installation. The harness does not auto-discover executables in a project. For Xyce and Code_Aster, supply `Xyce` or `xyce` and `run_aster` or `as_run` on the trusted PATH. PyMAPDL requires the optional `mapdl` extra, a licensed local executable, `PYMAPDL_MAPDL_EXEC` and explicit `SMATER_ALLOW_PYMAPDL=1`. These three external solvers were not live-tested on this Mac.
