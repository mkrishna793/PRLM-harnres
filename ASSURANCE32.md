# Smater V3.2 verification loop

Use `manual(section="rpl")` in the controller. In an isolated Python job import `from smater import assurance as a, rpl, verify`.

1. Run `book = a.inventory(paths)` over original input paths. Read `book["partial"]` and group `book["items"]` by path and section. Resolve conflicting revisions and classify exceptions with observed quotes. Never treat a skipped drawing, scan, table, incomplete source or empty candidate set as complete.
2. Record each governing limit with `bounds` and evidence. Set a clause for numbered sources. Use a separate row for each required value with scope, original units and exact clause. Use an observed exclusion and reason only if applicable. The automatic contract recognizes a unique register and column schema in the brief. Other formats need explicit delivery links.
3. Compare exact source paths, clauses and values in `a.reconcile(book, rows)` before shipping. Check the returned gaps, uncertainties and partial scans against originals. The section extractor is heuristic. Strong numeric directives with recognized units in numbered sections are blocking. Ambiguous text, tables and drawings require independent interpretation. The register gate also checks declared bounds, row scope, document revisions, units, capacity where specified and deliberately damaged copies. A PASS only applies to measured checks.
4. Use `a.Loop` with pure functions for dependencies, and checks returning booleans or dictionaries containing a Boolean ok field. Only change original inputs, without changing the acceptance criteria. A repeated input state stops the loop. A new instance is required when function definitions or hidden dependencies change. Report state and affected roots to the model when a repair needs judgment.
5. Pass `incumbent=result["incumbent"]` into the next `rpl.Program().study` or RPL study action. The incumbent is re-evaluated under every current case. Only feasible alternatives compete on worst-case objective. Supply model-specific constraints first. Independently cross-check selected results, re-read actual artifacts and repeat after each revision.

```python
from smater import assurance as a
plan = a.Loop({"current_A": 8, "resistance_ohm": 0.2})
plan.add("loss_W", ["current_A", "resistance_ohm"], lambda i,r: i*i*r)
plan.add("thermal", ["loss_W"], lambda p: p <= 10, check=True)
result = plan.solve(lambda faults, values: {"resistance_ohm": 0.1})
assert result["ok"] and result["values"]["loss_W"] == 6.4
test = a.challenge(lambda x: x["power_W"] <= 10, {"power_W": 6.4},
                   {"overload": lambda x: dict(x, power_W=11)})
assert test["ok"]
```

The example is a synthetic calculation. Real repairs must come from available design choices. The in-cell functions do not execute inside the host controller, and neither the source scanner nor the repair API grants filesystem permissions. Keep evaluation separate from solving.

## Register review

When a register is inferred, the reviewer must supply `audit.register_review` in a PASS decision. Include a `scope` string explaining how unparsed or irrelevant references were resolved and a `sources` mapping from one observed bound reference per active source file to an independent finding with the applicable row or clause and value. Include those references in `finish.refs`. Other binding sources found during review must be reconciled before passing. Use REVISE if evidence is missing. These are model judgments. The SDK records their origin separately from its automated checks.
