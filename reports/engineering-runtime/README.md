# Smater RPLM engineering runtime v2.1

Use this build for fresh, isolated work. The historical PLE package, solver queue and saved submissions retain their original behavior. No PLE trials ran for this update.

## Running the controller

Use [EngineeringSession](../../smater_ops/controller.py) with the same single-model gateway and isolated remote Python adapter as the previous autonomous controller. The prepared bundle is in `.smater/engineering-v2.1`. Launching the original checkout's `serve.py` still selects the historical controller. To package a new bundle, choose an unused directory.

```sh
.venv/bin/python -m smater_ops stage .smater/my-new-runtime
```

The bundle includes an updated PLE server, IPython worker code, dependency metadata and a SHA-256 manifest. It needs the installed dependencies and a compatible model gateway. It excludes credentials, datasets, model weights and solver images.

```python
from smater_ops.controller import EngineeringSession

with EngineeringSession(
    project_root, private_workspace, gateway=model, remote=isolated_kernel,
    requirements=[dict(name="supply", kind="calc", kernel="dc", limits=["current"])],
    require_physics=True,
) as session:
    outcome = session.solve("Calculate the supply power and verify the current limit.")
    print(outcome["status"], session.trace())
```

Use a disjoint workspace per goal. Supply `expected` for mandatory file paths and `readbacks={"ticket": trusted_probe}` for external state. Each probe must perform a bounded read of the appropriate project and exact requested change and return True only on a match. The standalone server cannot invent these host-specific probes. Detected write obligations block delivery without a probe.

## What happens each turn

1. The existing document readers version project chunks. The [SQL notebook](../../smater_ops/book.py) extracts recognized scalar spans and possible rules with reference, path, anchor and offset. A candidate stays unverified until selected. Unsupported units, scans and ambiguous text still require source inspection, visual tools or explicit binding.
2. The model gets a bounded view of active work, candidates, recent facts and results. Search hits steer candidate selection. The latest batch stays intact within the runtime's hard budget. Old rows remain accessible with `notebook(section="history",offset=0)` then `recall(job,offset)`. The first goal view follows the original long-input limit. Repeated lengthy goals use a marked extract and exact pages via `notebook(section="goal",offset=0)`. Extraction can omit important clauses. Reopen exact pages when checking constraints.
3. A work plan declares named source, calculation, trade, independent check, file, application and group obligations. Only the root can add work. SQL recursively reopens dependents after an input changes. A premature finish can schedule a missing branch, one edge at a time, under the existing depth, fan-out, step and spend bounds. Duplicate calls and cyclic dependencies are guarded. The host should pin critical work in `requirements`. A model-written plan can omit a requirement.
4. A calculation takes observed integer candidate IDs or named numeric facts such as `@bus.voltage`. It binds exact evidence, validates dimensions, checks balances and margins, and stores the result and edges. A failed replacement or stale source prevents the earlier answer from satisfying that obligation. All contributing source references must be cited at finish. A work item of kind `check` requires a named `independent` operation using sourced inputs and `save_as`.
5. A passing prior Python cell can supply an exact declaration prefix or a scoped patch with job ID, code hash and unique replacements. A patch inherits no test specification or artifact declaration. Every new cell still passes through the isolated executor. The existing output manifest, separate file review and format checks remain active.
6. A completed proposal remains scoped to the supplied model and declared checks. In particular the limit-name contract requires the named constraint to be evaluated. The engineering appropriateness of its direction, value and source still needs review.

## Physics and optimization

The staged IPython namespace exposes `eng.calculate(kind, inputs, limits=None)` and `eng.frontier(kind, options, limits, objectives)`. The same functions are available locally in [smater_ops.quick](../../smater_ops/quick.py). Use only trusted code in local IPython.

```python
from smater_ops.quick import calculate, frontier

case = calculate("dc", {"v":"24 V","r":"2 ohm"}, {"current":["<=","15 A"]})
assert case["values"]["power"] == [288.0, "W"]
assert case["margins"]["current"] == [3.0, "A"]

catalog = [{"v":"24 V","r":f"{r} ohm"} for r in [1,2,3,4]]
result = frontier("dc", catalog, {"current":["<=","15 A"]},
                  {"power":"min","current":"max"})
```

| Model | Scope |
| --- | --- |
| dc | One resistive load |
| pump | Incompressible steady duty, total efficiency |
| heat | Constant heat capacity, sensible heating |
| beam | Linear simply supported beam with one midpoint load |
| runoff | Rational peak flow under uniform intensity |

Positive magnitudes are required. The catalog comparison returns the exact nondominated subset of up to 512 supplied candidates. It cannot establish global optimality beyond the catalog. Residual checks test consistency within each model. They do not validate model selection, design codes or physical safety. Existing specialist solvers remain available through their original operations.

## Recovery

Reopen the same project, private workspace, goal and configuration with exclusive access after the old process has stopped. Completed scheduler jobs persist. Inspect `session.interrupted()` before any retry. A trusted operator may call `session.recover(ticket)` for a model decision or known read. The scheduler debits the entire reservation conservatively. This accounting policy does not measure actual billing.

For uncertain Python or application writes, inspect external state first. `session.reconcile(ticket, note)` records UNKNOWN and never replays the write. An unknown result cannot prove completion. If the task host is gone, the database alone cannot restore it. For the staged WebSocket server, set `SMATER_RUN_ROOT` to a private persistent directory to retain one workspace per connection. Its default remains temporary. A new connection never silently attaches to prior task data.

## Measurement and reproduction

```sh
.venv/bin/python -m examples.measure_engineering
.venv/bin/python -m unittest discover -s tests -p 'test_engineering_runtime.py'
.venv/bin/python -m unittest discover -s tests
```

The [paired measurement](context.json) used 200 synthetic files, 10,000 lines, an 8,338-byte goal and 44 scripted decisions per controller. Both visited the same 40 source references in order and recovered the first result with an identical digest. The script deliberately stops after that retrieval check.

| Serialized data | Previous ManagedSession | EngineeringSession |
| --- | ---: | ---: |
| Total model frame bytes | 665,760 | 232,633 |
| Largest frame | 21,758 | 10,170 |
| Last frame | 21,758 | 5,657 |
| Separate static prompt bytes | 7,668 | 5,673 |

Frame bytes decreased by 65.06% on this workload. Smaller tasks can incur extra notebook overhead. This comparison excludes model reasoning, images, tokenization and billing. A Pareto-frontier claim about the agent would require paired quality, cost and latency measurements on fresh representative tasks.
