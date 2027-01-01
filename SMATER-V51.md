# Smater RPLM 5.1 and RLB 3.1

The private solving workflow uses one reviewed graph from initial calculation through delivery. Each requirement has a source reference and an executable rule. A program contains up to 16 studies. Use separate study batches for larger plans. Calculations are scoped to the current task.

## Model workflow

1. Read sources and challenge scope with a child. Save the goal, requirements and material risks in working memory. Get plan approval and cite applicable bounds.
2. Read `manual(section="studio")`. Use a Studio program, with named inputs, units, examples and a deliberately wrong formula per rule. Link derived inputs to upstream case indices. Plain batches of 2–16 compatible studies are combined for execution. Keep writes separate.
3. Ask for `{"op":"compute","method":"studio","action":"research"}`. It returns the open risks and usable requirement references. Test each uncertainty against an observed value or independent limit. For example, a load may have been counted twice. Replace the names, reference and measurement below with actual evidence.

```json
{"op":"compute","method":"studio","action":"investigate",
 "risk":"feed","question":"Which load count matches the independent meter?",
 "refs":["actual-source-ref"],"alternatives":{"twice":{"power":{"i":4}}},
 "tests":[{"key":"energy","unit":"J","op":"==","value":48}]}
```

4. Choose 1–8 alternatives. Change a literal in its declared unit, optionally with `$index`, or supply `$rule` with expr, examples and mutant. Change inputs upstream of a derived field. Use up to 16 measurements with ==, <= or >= and optional index and absolute tolerance. Each investigation evaluates the measured dependency closure and shares identical computations within it.
5. Inspect the surviving cases, failing observation indices and trace. Ties need a separating measurement. If no case survives, check units and assumptions. If a rival wins, revise the study and repeat. Only a unique base result clears a risk. Use action research with a handle to inspect an earlier result. Revised inputs, rules, policy or risk notes require fresh evidence.
6. Build with `from smater import rlb`, `rlb.value(key,unit=...)`, `rlb.lineage()` and `rlb.research()`. Delivery replays the current experiments. The reviewer reconstructs checks from original evidence and reads actual outputs without inheriting producer values.

In a standalone SDK experiment use `rlb.investigate(steps, question=..., risk=..., refs=..., alternatives=..., tests=...)` with the same Studio program and fields. This API compares cases offline. The strict campaign additionally checks observed references, binds experiments to the current task, and enforces the delivery workflow. A matching reference cannot by itself prove that the measurement or interpretation is correct.

## Verification

Run `python -m unittest tests.test_research51 tests.test_delivery42 tests.test_task_mcp`. Inspect receipts before resuming an interrupted service action. A rejected local catalog page can be corrected. Never automatically replay a dispatched operation with a missing acknowledgement.
