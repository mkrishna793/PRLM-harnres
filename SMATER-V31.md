# Smater RPLM 3.1

The controller keeps the evidence graph, typed calculation graph, independent review, and task budget in the same session. A recursive engineering worker can offer its parent an operation with an equation, named inputs, units, applicability statement, ranges, examples, and versioned dependencies. The parent chooses whether to adopt it. This is model independent. It requires a model capable of returning the Smater action format.

## Quick start

With the project environment active, run `python -m examples.v31_cooling ./out` for a fully local study. It writes `cooling-study.zip` and a separate verification receipt. It does not start a benchmark, contact a provider, or spend inference credits.

In a standalone application use the following import.

```python
from smater_rplm.sdk import install
rpl = install().rpl
```

In Smater IPython or isolated task Python use `from smater import rpl`.

```python
p = rpl.Program()
x = dict(flow=[30, "L/s"], head=[40, "m"], rho=[1000, "kg/m3"],
         pump_eta=[75, "%"], motor_eta=[90, "%"])
print(p.plan("input_power", x))
out = p.run("input_power", x)
assert abs(out["values"]["input_power"][0] - 17440) < 1e-8
update = p.run("input_power", dict(x, motor_eta=[95, "%"]))
assert update["changed"] == ["input_power"]
```

Use `p.catalog(query)` to discover operations and `p.describe(name)` for their scope, unit conventions, and inputs. The planner works backward from the requested quantity. It groups independent calculations into waves. Scalar evaluation runs locally in dependency order. Use the existing plan scheduler for parallel independent jobs.

Use `p.compare(goal, inputs, limit=8)` to explore alternative methods for the same named output. Inspect disagreements and invalid paths. An incomplete search does not establish consensus. Pin justified choices with `methods={output: operation}`. Supply explicit case and entity tags to guard against accidental mixing of quantities. Direct calls like `p.dc_power(voltage=24, current=2)` expect the documented units. In a graph always pass units with values.

## Build an operation and return it to the caller

```python
branch = p.child()
branch.define("line_loss", {"i":"A","r":"ohm"}, "W", "i**2*r",
              [[{"i":0,"r":1},0], [{"i":3,"r":2},18]],
              ranges={"r":[0,None]}, scope="Single DC lead at fixed temperature")
offer = branch.offer("line_loss")
print(offer["definitions"])
p.accept(offer)
check = p.challenge("line_loss", [[{"i":5,"r":1},25]],
                    mutants=["2*i**2*r"])
assert check["status"] == "CHECKED_CASES"
```

Child definitions use arithmetic over SI quantities. Use `q(40,'L/s')` for a dimensional constant, declare meaningful ranges, and supply at least two distinct numerical examples in the declared port units. Registered operations may call each other in declared port order. General Python, imports, unbounded recursion and arbitrary callbacks cannot enter the host operation registry. Use isolated Python for CAD, simulation, nonlinear models, and custom library code. An example-tested operation still needs an independent physics check.

Save definitions using `p.export()` and restore with `rpl.Program.restore(data)`. Changes rebuild and retest dependent definitions before adoption. Cache keys include method versions and input dependencies. A digest checks content identity. It does not authenticate an author. Only promote reviewed operations to shared source control. The system never shares learned operations across benchmark tasks.

## Use through the five existing MCP tools

Keep the existing workspace gate, selected model, source obligations and review policies. After resuming with the user’s permission, inspect `smater_status` for version 3.1.0 and the `recursive_language` capability. Request `{"op":"manual","section":"rpl"}` inside a plan. The following are jobs for `smater_decide`.

```json
{"op":"compute","method":"rpl","action":"plan","goals":"dc_power","inputs":{"voltage":[24,"V"],"current":[2,"A"]}}
```

- Use `list`, `describe`, and `plan` during discovery. Resolve source conflicts, record applicable limits, and obtain any required plan approval before solving. Use `run`, `compare`, and `study` for computations. Use `{"$fact":"bus","unit":"V"}` to bind an observed source quantity. The notebook surfaces local operations, outstanding disputes and direct child offers. Trace a run with `action="trace", receipt=<handle>`. Check its current flag before reuse.
- A child sends `action="define", operation={...}`, including an explicit `order` list for ordered ports, then `action="offer", name=...` and finishes with cited findings. Its direct parent can use `inspect` then `accept` with the offer handle. Version replacement requires the inherited predecessor hash. Independent review starts from a fresh catalog.
- Keep registry mutations in separate turns. Batch independent reads or calculations. Use `python(language=true, spec=...)` to load the current scope as `PROGRAM` in an isolated cell. A Python cell changes only its local copy. Send changes back via a typed definition. Large studies belong inside the worker.
- A failed challenge records its counterexample or surviving faulty expression. Use `describe` to see disputed cases. Repair the definition using `replace=<old version>`, rerun `challenge`, then recompute affected calculations and rebuild or recheck affected outputs. Existing evidence and review gates still apply. An inconsistent reference needs adjudication. It cannot be erased by adding an easier test.
- A study enforces all specified limits across every case before evaluating a separate cost objective. It ranks by worst case on the supplied discrete grid. Unmodeled conditions, missing requirements and optimizer convergence remain engineering review responsibilities.

## Deliver and verify

Use `rpl.schedule(result)` for full-precision records. For a task with a prescribed file list, pass those records into the required template or the existing `docs` and `reports` APIs. For generic packages use `rpl.publish(...)` as in [the cooling example](examples/v31_cooling.py). The builder checks the ZIP contents, rows, summary, markdown and rendered file hashes before atomic replacement. Keep its SHA-256 outside the archive and rerun `rpl.audit_package(path, expected, sha256=...)` against an independent expected result. File identity and consistency cannot establish the physical assumptions.

## Verification

Run `python -m unittest discover -s tests`. Optional engine tests need their executables on PATH and the matching Python bindings. Set `SMATER_TEST_OMPYTHON=1` to exercise the local OpenModelica socket. Engine availability inside a particular task container depends on its image. The host does not install packages into an active problem.

The synthetic example exercises sizing, hydraulics, motor capacity, current, economics, mutation tests, independent enumeration, and document generation. It is a regression case. Evaluate actual model efficiency on held-out projects with equal budgets, model settings, and scoring. Include the cost of building operations and checking results.
