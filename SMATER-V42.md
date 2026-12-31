# Smater RPLM 4.2 and RLB 2.0

## What the runner enforces

All production PLE file sessions enter through `run_ple` and the engineering controller, regardless of the model provider. The release builder pins that controller for staged workers. A model cannot switch off checks in a tool request. Antigravity uses the same five MCP tools. Verify the loaded harness and SDK both report 4.2.0, `rlb_core` is true, and `rlb_version` is 2.0 before starting a new attempt.

1. Read primary sources. Record the task goal, one to sixteen grounded requirement memos and the work dependencies. Obtain a separate plan review. Record applicable constraints, exceptions and units before final calculations.
2. Each approved requirement needs a measurable study. For a document use a real reconciliation such as unique registered rows versus applicable source rows. A study includes a typed operation, two distinct worked examples, a faulty alternative that the tests must reject, and final cases. No arbitrary code executes in the expression language.
3. Use `compute(method="studio",action="program",steps=[...])` for one transaction. The compiler resolves dependency links, converts compatible units and evaluates cases in topological order. A cycle, incompatible port, failed example or surviving mutant rejects the batch. Single `action="study"` operations remain available.
4. The root can use checked values in isolated Python. Document and serial build jobs compile into the same output path. The controller verifies all current studies before a manifest write or recheck. Writes are never replayed by RLB. An output must match its bound manifest and cell.
5. A separate review reads the actual outputs and derives expected results independently. It receives operation signatures without producer results. It must give each requirement an artifact location, measured comparison and fresh probe. The host recompiles, replays, evaluates the probes and checks measured values against final cases. Approval is tied to the task inputs, plan, bounds, language, studies and delivered manifest.
6. A changed source, approved plan or bounds revision makes old studies ineligible. A changed upstream value invalidates linked consumers. Recompute the affected chain together, then rebuild or recheck and review. `notebook.assurance41.missing` lists gaps. The historical name is retained for client compatibility.

## Shortest example

Run `.venv/bin/python -m examples.rlb42` for a synthetic runoff, pumping, electrical and structural calculation. See [the executable example](examples/rlb42.py) for the assumptions and independently specified expected values.

```python
from smater_rplm.sdk import install
from examples.rlb42 import steps
sdk = install()
receipt = sdk.rlb.solve(steps())
assert sdk.rlb.replay(receipt)["values"] == receipt["values"]
```

Inside an isolated task cell use `from smater import rlb`. The same API is available via `Kernel.tool("rlb", {"steps": steps()})`. The standalone SDK validates calculations and returns a receipt. It has no authority to approve a campaign delivery. Use the controller to bind results to real sources and files.

A compact controller job can use the built-in SI rule catalog. Substitute your approved requirement keys and data.

```json
{"op":"compute","method":"studio","action":"program","steps":[
  {"requirement":"power","kernel":"dc.power","cases":[{"v":12,"r":6}]},
  {"requirement":"energy","name":"load_energy","fields":{"p":"W","t":"s"},
   "unit":"J","expr":"p*t","mutant":"2*p*t",
   "examples":[[{"p":2,"t":3},6],[{"p":4,"t":1},4]],
   "cases":[{"p":{"from":"power","index":0},"t":2}]}
]}
```

In root Python, use `rlb.value("energy", unit="J")` for the first final case. Set `index` for another case. Only the root receives that copy of results. A verifier can page through `compute(method="studio",action="probes",offset=0)` if the signatures do not fit inline. A review cell builds named checks from its own readback of the delivered file, then uses `verify.proof(OUT, checks, coverage, claims=locations, probe={"power":[{"v":6,"r":6},6],"energy":[{"p":3,"t":4},12]})`. The probe must be outside the worked examples and project cases. Use the same units as the corresponding operation. Supply witnesses for all numeric bounds as usual.

## Scope and audit

- `rlb.catalog()` lists nine SI outputs from five screening models. The quick calculation and finite frontier paths check them against a separate numerical implementation. The controller also cross-checks stress, three-phase power, Manning flow and drive power via independently evaluated balance equations. Other specialized simulations need a relevant study or reconciliation for each approved requirement.
- Links select a zero-based case in the same batch. The limit is 16 study keys, 128 cases per key and 512 cases per program. Controller jobs retain the existing 24 KB declaration limit. Keep large searches in isolated Python and publish the governing cases. Use plain numbers in each declared unit. Mutations, builds and app writes stay separate.
- `run.json` reports RLB program and study events, dependency edges, build bindings and verified requirements. Project SQLite holds the immutable studio events, active study references, build bindings and signed-off evidence. These are counts of records, not provider calls. The checks cover the approved plan, so review the plan against all original sources for omitted requirements.
- V4.1 definition snapshots are integrity checked and recompiled. Old approvals do not establish V4.2 verification. Existing paused workers retain their staged code until the operator stages a new run. Never relabel earlier scores. Unscored component fixtures may explicitly use `require_files=False` to test earlier tool layers independently. Production PLE does not expose that choice.
- The harness can enforce execution and evidence. It cannot guarantee that the governing formula, source interpretation or assumption is correct. Independent probes and negative tests reduce risk. They do not certify engineering safety or predict a benchmark score.

Run the focused tests with `.venv/bin/python -B -m unittest tests.test_rlb42 tests.test_core42 tests.test_delivery42`. The suite uses local fixtures and spends no model credits.
