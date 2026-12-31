# Smater 4.1 · tested Studio programs and delivery evidence

The Antigravity workspace enables this policy with the two operator files `require-plan-review` and `require-assurance41` in the private campaign. Legacy campaigns keep their existing gates. The SDK is also usable without an MCP client.

1. Derive source-linked requirement memos and a work graph. Ask a Smater child to review the plan. Approved requirements stay open.
2. Register governing limits. A ready numeric register automatically compiles boundary programs, exercising the lower side, exact threshold and upper side of each limit. The host compares their decisions to direct comparisons in the same declared units. Policy programs have separate scope from the solution language.
3. Select a material rule and use one standalone root job. The harness tests the model's formula against two known cases and a faulty alternative, builds a typed child operation and generator, promotes it, replays it and returns the results. Use actual project inputs, including the delivered design. The model chooses the rule, sources and fault. Arbitrary Python is never silently rewritten.

```json
{"op":"compute","method":"studio","action":"study","requirement":"energy","name":"duty","fields":{"load":"W","duration":"s"},"unit":"J","expr":"load*duration","examples":[[{"load":2,"duration":3},6],[{"load":0,"duration":9},0]],"mutant":"2*load*duration","cases":[{"load":5,"duration":6}]}
```

In Python, use `studio.study(studio.Language(), **rule)` with the same fields except op, method, action and requirement. The program runs a linked batch of up to 128 cases. Append ordinary calculations or call the existing worker, pipeline, document, graph and search tools where relevant. For non-numeric projects use a real reconciliation rule over counts or other measurable properties, with unit `1`.

4. Build from those results. Independently review sources and reopen the delivered files. Use a new input and a separately derived expected value. A model can still misunderstand a source rule. A recognized location is an evidence pointer, not a semantic interpretation guarantee. For a ZIP, give the exact member. The host checks the current manifest, claim coverage, named values, probe, measured bounds and the configured source and plan reviews. Keep missing evidence open.

```python
from smater import verify
# Illustration for a single-goal task with one exported energy_J column.
import csv
with OUT[0].open() as stream:
    rows = list(csv.DictReader(stream))
verify.partition(["A"], delivered=[row["id"] for row in rows])
actual = float(rows[0]["energy_J"])
checks = {"energy":[actual,"==",sum(5 for _ in range(6)),"J"],
          "unique":[len(rows),"==",1,"row"]}
verify.proof(OUT, checks, {"g1":"result.csv#energy_J"},
             claims={"energy":"result.csv#energy_J"},
             probe=[{"load":3,"duration":5},sum(3 for _ in range(5))])
```

Include all goal IDs, all requirement keys and any required profile, witness and register checks. The latest study's named measured value and unit must match a case. Re-run with updated cases when a design changes. A different rule needs a new name. Reviewers can return REVISE. A changed plan, input version, language, manifest or register invalidates prior sign-off.

Audit with read-only access to the attempt workspace. Studio suggestions and manual reads are separate from executions. Count actual root studies in `studio_event` with action `study`, automatic checks with action `boundaries`, and inspect `assurance_active` and `assurance_evidence` for the final receipt per requirement. Preserve the whole database, including its WAL, during recovery. Evidence remains private and is excluded from the benchmark upload.


## Early discovery and short calls

In each non-review frame, the controller looks for repeated, successful isolated Python reads with the same source shape and assertion tests. It derives small typed operations in the frame's own namespace. For a moving slice with explicit bounds, Studio compiles the page calculation in a child language, challenges a faulty alternative and replays it in the parent. There is no extra model turn. The MCP adapter also supports a worker already waiting for a decision.

Read `smater.discovery` on MCP or `notebook.discovery` in the core. Inspect the source job before use. When the operation fits, send one of these jobs in a normal plan, replacing the id and arguments with current values.

```json
{"op":"reuse","id":"<current id>","pages":3}
{"op":"reuse","id":"<current id>","args":[1500,2000]}
```

`pages` advances from the most recent upper bound by the last width. `args` supplies the complete ordered list of variable literals shown on the card. Check that the source, labels, units and assertions still fit. Use a fresh cell if they change. At most 16 jobs are allowed after expansion, subject to ordinary limits. Operations keep the original tests and run through the same isolated executor. No prior output is substituted for fresh evidence.

The controller records promoted discovery programs in `discovery_program`. The bridge records generated handles, recognized calls, explicit expansions and Studio traces in `turns/routing.jsonl`. For workers started before this upgrade, use the bridge records. Discovery does not verify requirements. A separate material Studio study and independent source-based review are still required for the guarded campaign.

