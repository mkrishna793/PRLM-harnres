# Inside Smater RPLM 2.1

[Overview](../README.md) · [Controller and SDK](../SMATER-V2.md) · [Engineering](../ENGINEERING-21.md) · [Documents](../DOCUMENTS-22.md)

## Follow one design change

Suppose a pump schedule changes from 180 to 210 kPa at the same flow. Which results can be reused?

1. Record the revised schedule and the passage that governs the duty. Retain the earlier source as history. A filename marked “superseded” signals a conflict that the model must resolve.
2. Register the pressure requirement, units and source. Keep the decision and any unresolved assumptions in memory. A cited observation and a design assumption have different roles.
3. Define the calculation dependency from pressure and flow to pump power, motor input, apparent power and line current. With the same named graph and unchanged dependencies, the controller can reuse unaffected calculations. Arbitrary Python cells need explicit reruns.
4. Ask a child to check the governing case from the source. The child receives a scoped assignment. It returns observations, source references or a blocker to its parent. A second pass with the same model can still share the original mistake.
5. Update the schedule and memo, check identifiers across both files and reopen the final bytes. The reviewer should reconstruct the governing quantity independently and explain any discrepancy. A revision requires fresh checks against the changed deliverable.

The [runnable example](../examples/pump_duty.py) demonstrates step 3 at one operating point. The [calculation graph example](../ENGINEERING-21.md) shows how to express dependencies.

## Execution paths

| Path | Use it for | State and lifetime |
| --- | --- | --- |
| [Python SDK](../smater_rplm/sdk.py) | Calling engineering, document and verification helpers in a trusted script | `sdk.install()` exposes `smater.eng`, `io`, `docs`, `reports` and `verify` in that interpreter |
| [IPython kernel](../smater_rplm/kernel.py) | Iterating on a model or sweeping parameters | Variables survive cells in a living kernel. Persist inputs and results needed after a restart |
| [Isolated Python](../smater_rplm/isolation.py) | Building or checking files in a task environment | Each cell receives explicit code, tests and artifact paths. The worker injects the SDK when requested |
| [Recursive runtime](../smater_rplm/runtime.py) | Defining custom tasks with dependencies and a model callback | A local workspace tracks jobs, events, evidence and reservations |
| [Engineering session](../smater_ops/controller.py) | Coordinating a solve, collecting outputs and handling review | A staged controller tracks work and observations for a single attempt |
| [MCP server](../examples/antigravity_mcp.py) | Using the model chosen by a connected client | The client answers one outstanding request at a time. The campaign owns the queue |

## Planning, memory and evidence

The [scheduler](../smater_rplm/scheduler.py) tracks job dependencies. The [planner](../smater_ops/planning.py) handles tool plans. Group independent source queries together. Name intermediate results for dependent reads. Keep writes to the same deliverable sequential and validate each stage before publishing output. See [plan and graph syntax](../ENGINEERING-21.md#plan-calculate-and-trace).

- **Source evidence** belongs to a specific project and version. Preserve the file, page or location, and the observed quantity. Use [document checks](../DOCUMENTS-22.md) to confirm an exact clause and value. A text match alone cannot tell you which standard governs.
- **Working memory** stores decisions, assumptions and risks. The [working memory code](../smater_ops/working_memory.py) and [automatic observations](../smater_ops/auto_memory.py) serve different purposes. Keep explicit evidence for anything that will decide feasibility.
- **Context** holds the current assignment, available budget, relevant memory and recent results. Older output can be summarized. Use the specific job ID and offset to retrieve a missing detail. See [context assembly](../smater_ops/focus.py) and the [memory design](../RPLM-Memory.md).
- **Audit** tracks activity separately from the model context. Run `.venv/bin/python -m examples.efficiency /private/path/to/attempt` on a completed attempt. Compare calls, jobs, recalls and provider usage separately. Unreported token counts or costs are unknown.

## Choosing a calculation

Use `compute(method="recommend", query=..., inputs=...)` for discovery and inspect units and assumptions before accepting a suggestion. The [SDK source](../smater_rplm/smater_eng.py) defines the exact signatures.

| Discipline | Examples | What the model must establish |
| --- | --- | --- |
| Civil | `bearing`, `settlement`, `manning` | Soil layers, controlling water level, load case and method applicability |
| Structural | `rectangular_rc`, `compression`, `stress` | Geometry, material properties, restraints, design basis and code edition |
| Electrical | `three_phase`, `voltage_drop`, `ampacity`, `fault_current`, `nodal` | Supply convention, topology, impedance basis and applicable derating |
| Mechanical | `drive_power`, `head_loss`, `moist_air`, `lmtd`, `ntu` | Fluid state, operating envelope, efficiency definition and losses |

For a custom model, use a tested cell and include an independent limiting case or balance. Express feasibility constraints before minimizing cost. Directly verify the chosen alternative against every applicable case.

## Delivery and repair

Use the exact collector paths in the task. Declare required filenames, table columns, IDs and cross-file joins. Generate outputs using [report helpers](../smater_rplm/smater_reports.py) or a task cell. Inspect the published bytes using [verification helpers](../smater_rplm/v2_checks.py).

A useful review covers both evidence and arithmetic. Cross-check critical values against an alternate source or a separately derived calculation. Record the first failing input, source or output, then rebuild just the affected stages. Recheck the final files and their hashes. For a returned revision, unchanged reading progress may carry over under the conditions in the [review guide](../ENGINEERING-21.md#review-budget-and-measurement).

A seal records what was delivered. Benchmark scoring is a separate process with its own checks and, where required, model judging. Preserve the exact attempt ID and artifact hashes when comparing results.

## Optional engines

```sh
uv sync --locked --python 3.12 --extra cad --extra circuits --extra optimization --extra modelica
.venv/bin/smater engines
```

The extras install Python dependencies. Native solvers such as ngspice, Xyce, CalculiX and OpenModelica need separate installation. A trusted operator may point `SMATER_SOLVER_PREFIX` at an absolute installation prefix containing `bin/`. Verify availability in the actual worker. A solver on the host may be unavailable in a task image. See [engine discovery](../smater_rplm/engines.py) and [offline acceptance](../SMATER-V2.md#running-offline).

## Operational boundaries

Keep source snapshots, credentials, attempt directories, private receipts and evaluation material off Git. Stage a fresh runtime for new work. After an interruption, compare the saved request ID, decision receipts and output hashes before resuming. Avoid duplicating a model request or a write when its outcome is unknown. See [MCP recovery](../examples/phase19.md) and the [staging implementation](../smater_ops/release.py).
