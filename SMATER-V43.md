# Smater 4.3 · Sources, decisions and deliverables

A reviewed requirement anchors each active RLB study. Root Python can inspect `rlb.lineage()` for its formula, cases, upstream studies, references, values, units and binding. Rebuilding after a change requires a fresh receipt. A reference to a document alone cannot establish that a particular formula or interpretation is correct.

## SDK

```python
from smater import evidence43
g = evidence43.Graph()
for key, role, value in [('rated','rated','80 kW'), ('hot','derated','60 kW')]:
    g.add(key, 'ratings.txt', '2.1', value, role=role, scope='motor',
          quote='Rated capacity 80 kW and derated capacity 60 kW.')
g.choose('service', ['rated', 'hot'], mode='min', reason='Thermal rating controls')
g.write_register('register.xlsx')
print(g.narrative())
assert g.verify_register('register.xlsx')['ok']
```

Use `g.study(rlb.solve(steps), links)` to replay a program. Map each literal case port such as `power[0].v` to a source key or prior decision. The graph follows upstream case links automatically. A changed receipt, missing operand or incompatible value fails. Export `g.snapshot()` for provenance. Keep private review metadata outside the deliverable.

The compiler writes CSV, TSV and XLSX. In a workbook use `template=`, `sheet=`, `first=` and `columns={template_header: field}` to map document, clause, value and applies_to. Check the finished file or ZIP. `verify_package(path, member=..., narrative=..., schedule=...)` checks the projected rows, statement lines and CSV schedule from `g.schedule()`. For bespoke formats use explicit joins and separate design checks.

## Independent checks

In a prepared open register the isolated file review rebuilds the primary-source inventory, checks the active bounds, looks for companion values in linked statements and checks formula coefficients. It compares normalized units and clause locations against serialized rows. Partial scans missing a critical excerpt and missing linked evidence block a clean receipt. Closed enumerations keep their exact source-defined scope. Unknowns outside these checks remain visible for independent review. Neither a green receipt nor a model review establishes exhaustive interpretation of arbitrary diagrams or prose.

Test with `python -m unittest tests.test_evidence43 tests.test_delivery42 tests.test_trace_register tests.test_core42`. Include omitted inputs, alternative choices, stale documents, dimension swaps, equivalent units, changed citations and corrupt schedules in regressions.

