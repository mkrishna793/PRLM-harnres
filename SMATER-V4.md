# Smater RPLM 4.0 and SDK 4.0

A child can propose a type, a calculation, and a generator for a family of designs. The parent chooses what to import. Each result records which version ran. A changed premise can invalidate a design and its report while retaining a replayable record of the old design.

## Run a complete local example

From a provisioned checkout with the project environment installed, run the following command.

```sh
.venv/bin/python -B -m examples.v4_review
```

[The worked example](examples/v4_review.py) uses a synthetic DC heater to illustrate electrical and thermal coupling. It compares three resistors at two voltages. A low resistance draws excessive current and a high resistance misses the heating target. The 10 ohm design meets both conditions. The example tests a second expression for power, stores versioned results in SQLite, writes a ZIP with XLSX, Markdown and JSON, then reopens it to audit the final bytes. It runs in temporary storage. Call `study(Path(...))` with an empty project directory to keep the files. This example uses explicit problem data and a manually selected model. It demonstrates execution and evidence handling. It does not measure an LLM's success rate.

## Using the language

In operator Python, call `from smater_rplm import sdk` then `s = sdk.install()`. In an isolated Smater Python cell, import the required names directly with `from smater import studio, closure, explore, trace`. The worker receives the additional source modules on demand. Use literal imports so the transport includes the extended SDK.

1. Use `studio.resolve(goals, available)` to inspect a dependency tree and missing inputs. Check each physical assumption against sources. A matching dimension alone cannot distinguish supply types, loading conditions or temperature conventions.
2. Create a `studio.Language()`, declare an object schema with units and discrete applicability labels, then define operations with examples and independent boundary cases. Use `challenge` to exercise faulty alternatives. Restrict each operation to its valid context.
3. Build candidate generators using product axes, paired axes, inclusion and relational guards. Fork with `child()`, inspect `offer(name)` and import a compatible offer with `accept`. Changing the parent can invalidate an outstanding offer. Rebuild the child against the new parent. Do not discard the original definition.
4. Retain `export()` snapshots for `Language.restore(snapshot)`. Use `revise(section, name, changes)` to create a new language and rerun the same cases. An old result remains historical. Inspect its source and version before using it as evidence.
5. Use `Language.explore` with named cases, bounds, objectives and an independent reference function. Inspect errors, stopped status, margins, feasible counts and binding cases. The returned frontier can be a limited view. A complete enumerated search only covers the specified candidates and cases. A second formula can still share a bad premise.
6. For linear models use `explore.linear` with normalized inputs. Check status, residuals and solver gap before describing optimality. For feedback loops use `studio.couple` with a convergence tolerance and bounded iterations. A failed iteration returns no accepted state.
7. `studio.batch` uses named dependencies, executes ready reads in parallel and isolates jobs marked `write`. Declare every mutation. A failed branch blocks its descendants while unrelated branches may finish.

## Model interface

Use the existing MCP entry points. The private controller routes jobs through `compute`, `manual`, `python`, and the existing review workflow. The workspace hook and solver permissions stay in force. Use a fresh MCP process after updating the checkout. Check that the harness and SDK report `4.0.0` and the capability list contains `sdk_v4`. A running worker may still hold the preceding code. Follow the existing campaign recovery procedure before resuming. Never duplicate a decision.

- Request `manual(section="studio")` for valid declarations. `compute(method="studio", action="batch", steps=[...])` commits object, operation and generator declarations together. Use one mutating job at a time.
- Use `resolve`, `run`, `explore`, `list`, `describe`, `challenge`, `revise`, `compare`, `history` and `trace` on this method. Bound facts are refreshed before execution. Save the returned handle and revision. The notebook includes the current generators and offers. Use `recall` if the inline budget cannot carry all results.
- A child uses `offer` before finishing. Only a completed direct child's current proposal may be inspected and accepted. Keep the independent reviewer separate. A passing example, accepted offer or successful worker call does not close an engineering requirement.
- Model-generated expressions stay in the scoped expression language. General code belongs in the isolated Python tool. There is no new arbitrary host command or external model route.

## Evidence and submission

Keep one `closure.Graph(path, project)` per project. Add a node for each source revision, decision and assumption. Use `calculate` with explicit parents to record a typed run. `impact` identifies dependent nodes, `explain` follows their exact historical edges, and `context` surfaces stale items. A replacement must name the old revision. The graph only sees declared edges and updates. Callers must register changed sources. Replay checks the recorded language, inputs and result digest. Retain the matching runtime for long-term reproducibility.

Use `project.discover` and `closure.obligations` to assign decisions to source candidates. Record each exclusion with evidence and rationale. State which conditional branch applies. Link a superseded requirement to the mandatory replacement. Partial discovery and unresolved conflicts must remain visible. Compare the ledger with a separate source and deliverables checklist before publication. Source discovery is heuristic and the model must resolve applicability and precedence.

For an XLSX register and Markdown basis, use `closure.publish` with the expected keys, sheet name, template if needed, column mapping and any additional required root files as bytes. The default strict check reopens the source, compares its digest, requires the exact document basename and locates the quote in the cited section. A derived value must include an independently reconstructed value, a formula using the declared premises, and authority evidence via `methods={key: dict(path=..., digest=..., quote=...)}`. Unknown sections, including unreadable scans, need review. Never fabricate a clause. A quote match establishes location. The reviewer still has to determine whether the clause actually governs the calculation.

Publication uses a temporary ZIP and only replaces the target after audit. Call `closure.audit` on the final archive. Use `strict=False` only to check packaging without verifying citations. Additional files are checked against caller-provided bytes and need their own semantic verification. Other submission formats use the existing document, CAD and workflow tools and a task-specific readback. Preserve required naming and templates. No generic packaging pass establishes an official score.

## Offline engineering engines

The application and worker use separate interpreters. Both workspaces share one operator-provisioned worker. An isolated Python cell cannot directly reach its host interpreter. Models use the mediated numerical jobs below.

```json
{"op":"compute","method":"workers","action":"discover","query":"friction"}
{"op":"compute","method":"workers","action":"batch","jobs":[{"method":"darcy","inputs":{"Re":100000,"relative_roughness":0.0001}}]}
```

Operator Python can use `s.workers.discover()`, `s.workers.example(name)` and `s.workers.batch(jobs)`. Review example input names, units, scope and limits before submitting jobs. Identical jobs share a result within the batch. A process timeout or failed calculation yields an error. An adapter covers a specific model and does not expose every API in a package.

| Area | Catalog operations |
| --- | --- |
| Fluids, thermal and properties | `darcy`, `lmtd`, `water_density`, `water_cp`, `air_cp` |
| Civil, water and site | `nq`, `water_network`, `storm_pipe`, `footprint` |
| Structures | `concrete`, `beam` |
| Circuits and power | `dc_resistor`, `feeder`, `dss_drop` |
| Units and calculation display | `si_work` |

The supplied worker lock targets CPython 3.12 on Apple Silicon macOS. From an installed checkout use `sh examples/install_offline40.sh --check` to verify pins and run tests. On a new machine use `--provision` with uv, a C/C++ build toolchain, CMake, Ninja and package access. To build offline, copy a compatible populated uv cache first, set `UV_CACHE_DIR` to that path, and use `--offline`. The lock pins versions and needs compatible package artifacts. It is not an embedded distribution of native binaries. The script builds swmm-toolkit from source and preserves existing installations. Use `SMATER_ENGINE_PYTHON` to select a separately provisioned worker in an operator-controlled launch environment.

Worker processes use a temporary working directory and a minimal environment. Numerical arguments are validated against a catalog. Isolation from arbitrary task code depends on the existing task container. Provisioning and running trusted native libraries require normal host software controls.

## Release checks

| Phase | Implementation | Main check |
| --- | --- | --- |
| 36 | Typed object schemas and context labels | Reject physically incompatible contexts |
| 37 | Scoped operations and counterexamples | Reject bad dimensions and test erroneous formulas |
| 38 | Composable generators and versioned child offers | Reject stale or tampered transfers |
| 39 | Project graph and method discovery | Replay exact versions and invalidate dependents |
| 40 | Shared numerical workers | Run the 15 adapter fixtures with pinned dependencies |
| 41 | Multi-case search and mixed integer optimization | Inspect limits, residuals and incomplete coverage |
| 42 | Coupled system iteration | Reject nonconvergence and inconsistent assumptions |
| 43 | Dependency batching and memory | Check write ordering, blocked branches and compact handoff |
| 44 | Requirements, citations and archive readback | Reject missing clauses, changed inputs and altered reports |
| 45 | SDK, controller, isolated transport and MCP | Exercise a complete example through the isolation boundary |

```sh
SMATER_TEST_PACK=yes .venv/bin/python -B -m unittest discover -s tests
```

Optional native engine tests depend on the matching executables on PATH. Run the full external benchmark separately on held-out tasks. Record model, task revision, engineering errors, tokens and wall time before comparing versions.
