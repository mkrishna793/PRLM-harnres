# Smater RPLM 5.0 and RLB 3.0

Smater runs a model's engineering studies and records evidence. Recursive Language Building (RLB) is the part that defines reusable operations, connects them and tests the resulting programs. V5 keeps the existing Studio, Python worker, offline tools and MCP tool names. It introduces one versioned problem graph for interpreting requirements, evaluating designs and producing consistent deliverables.

## Run a complete example

In an installed environment with the repository as the working directory, run

```sh
.venv/bin/python -B -m examples.v5_decisions
.venv/bin/python -B -m unittest tests.test_v5 tests.test_v5_generalization tests.test_v5_integration
```

The [example](examples/v5_decisions.py) creates synthetic sources, compares a pump and motor at two duties, interrupts a finite search, resumes it, verifies the selection and rereads a ZIP. The example cleans up its temporary files. To inspect its output, use a new empty folder.

```python
from pathlib import Path
from examples.v5_decisions import run
from smater_rplm import rlb

folder = Path("demo-v5")
folder.mkdir()
print(run(folder))
print(rlb.methods()["line_current"])
```

The same language is available as `rlb` in extended isolated SDK cells. In a normal Python application use `from smater_rplm import rlb`. Use the host-approved task paths for artifacts. A locally checked archive still needs to go through the harness delivery protocol.

## Development phases

| Phase | Capability | Implementation and behavior |
| --- | --- | --- |
| 46 | Shared graph | `rlb.Problem` tracks nodes, dependencies, units and revision. The host reconstructs supported Studio studies and program links through `rlb.execution_graph`. |
| 47 | Executable brief | `understand` accepts explicit requirements. Map each to evidence or executable checks with `cover`, then validate. |
| 48 | Decision record | `source`, `conflict` and `resolve` retain competing limits and rejected alternatives with reasons and provenance. |
| 49 | Consistent reports | `records` generates register, schedule and narrative data from the verified selection. `compile` and `seal` create and reopen the package. |
| 50 | Competing interpretations | Branch the representation, document the interpretation and use `compare` to seek a case where results differ. Envelope alternatives expose aggregation disagreements. |
| 51 | Language synthesis | `synthesize` proposes bounded operation chains from declared ports. Inspect the chosen chain before `apply`. Define custom unit-aware expressions where needed. |
| 52 | Offline methods | `methods` exposes 16 built-in calculation cards with scope, ports, formula, assumptions, ranges and an executable example. |
| 53 | Multi-case search | `explore` applies screening and exact constraints across scenarios. `optimize` selects from the finite feasible frontier. Use `sensitivity` for specified variations. |
| 54 | Reconstruction | `verify` checks integrity, reconstructs the design without cached values, then compares critical values with supplied references by case and unit. |
| 55 | Recursive scopes | `branch`, `revise`, `rebind` and `merge` isolate edits and guard against stale parents. `attach` imports a scoped Studio result with its binding. |
| 56 | Batching | Execute the dependency order across designs and cases. Reuse common pure calculations, and screen before performing more expensive work. |
| 57 | Recovery | `save` and `Problem.restore` preserve graph state. Search checkpoints bind progress to the problem and search settings. `affected` identifies dependent work. |
| 58 | Adversarial checks | The regression suites mutate references, documents, bounds, inputs and recovery records. These tests run during development. |
| 59 | Context and budgets | `context` gives a bounded overview. `explain` expands a dependency. Bound exploration explicitly and keep incomplete searches distinct from completed ones. |
| 60 | Integration | The tests exercise all four disciplines, combined systems, SDK cells, Studio, output readback and recovery. |

## Using the graph

Start with the original brief, authoritative sources and explicit acceptance criteria. Check the scope and units of each clause, including alternatives. Record separate constraints even if another bound governs the same calculation. A value appearing in a narrative alone does not satisfy a register obligation. Capture evidence in the supported source form, including the clause and nearby literal text. Use the existing document and CAD tools for extraction when needed.

```python
from smater_rplm import rlb

g = rlb.understand("Check circuit dissipation", requirements={"heat": "Report DC power"})
g.input("voltage", 12, "V", reason="measured terminal voltage")
g.input("current", 2, "A", reason="measured load current")
g.derive("watts", "dc_power", voltage="voltage", current="current")
g.cover("heat", "watts")
g.reference("watts", {"base": [24, "W"]}, method="independent fixture")
```

Use `g.assume_for("stress", loading="uniform_axial")` and `g.assume_for("soil", loading="concentric")` on the corresponding derived nodes when a single project involves different loading assumptions. Local values override global defaults only for the named operation on that node. For nested operations, identify the prerequisite using `method=`. Unknown and unrelated conditions fail validation.

For a full search, use the example's explicit input assumptions, design options, cases, limits, objective and evidence. Preserve separate references for every computed critical output and directly reported input, with every case represented. Choose tolerances justified by measurement quality and units. Reject missing references. Where two rules plausibly apply, compare branches on the same inputs and document the source that determines which branch to use.

A typical run ends with the following checks.

```python
report = rlb.explore(problem, budget=1000, checkpoint=checkpoint)
if not report["complete"]:
    raise RuntimeError("Resume the same search before making a final selection")
verified = rlb.verify(rlb.optimize(report))
if not verified["ok"]:
    raise ValueError(verified["errors"])
archive = rlb.compile(verified, output_path)
receipt = rlb.seal(verified, archive)
```

Use `resume=True` and the same strategy and checkpoint to continue. Use a different checkpoint for each branch and a single writer per file. Any input, operation or source change needs a new check. Keep generated files and source files separate. Pass the same register, schedule, narrative, templates, capacity and extras options to both delivery calls. The compiler is for supported structured layouts. Use the task's dedicated builders and independent format checks for other deliverables such as CAD drawings. Additional files are checked for byte identity, which alone cannot establish their engineering validity.

## Scope of assurance

The host automatically reconstructs studies that use the integrated Studio path. A model must still supply an accurate interpretation, evidence, cases and meaningful reference values. Plain Python is available and arbitrary code does not automatically become a verified graph. Extraction from free text is a starting point, and coverage is relative to the obligations actually declared. Replaying a formula can catch stale state but cannot disprove a shared wrong assumption. Use a separate derivation, measured data or an independent solver for reference values.

A complete finite search describes the declared candidates and operating cases. It gives no guarantee over unmodeled cases or a continuous domain. Fingerprints detect accidental changes and stale inputs in trusted local storage. They do not authenticate hostile checkpoints. The worker's process and file isolation remain separate controls. Test results describe software behavior on supplied cases. They do not certify an engineering design or predict competition scores.
