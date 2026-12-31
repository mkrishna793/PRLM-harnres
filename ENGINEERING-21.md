# Smater engineering features 2.1

The V2 transport stays at 2.0.0 for compatibility. New builds report `engineering_features.revision` of `2.1` through status. Use a newly staged runtime for a new attempt. Never replace code in a pinned worker or replay a previous submission.

## Plan, calculate and trace

1. Read the objective and identify the physical quantities, relevant standards, declared outputs and uncertainties. Use `compute(method="recommend",query="…",inputs={…})` to rank scalar SDK methods. A recommendation is a shortlist. Check the units, missing inputs and applicability in the source. Keep custom modelling in tested isolated Python.
2. Put independent reads together, up to 16 jobs. A read can set `"as":"data"` and a dependent read can reference `"@data.hits[0].ref"`. Use a result only where its meaning is clear. An ambiguous source requires inspection. The compiler can group non-adjacent pure reads. It refuses to cross writes, model jobs and other operations with unknown effects. Use a single root builder for output files.
3. Use a named calculation graph for coupled pure functions. Set `preview` to true to see execution waves without running any calculation. Submit the same name and updated inputs to recalculate changed stages. Graphs execute in dependency order. Graph waves describe available independence and do not promise parallel CPU execution.

```json
{
  "op": "compute",
  "method": "graph",
  "name": "duty",
  "inputs": {"pressure": 200000},
  "stages": [
    {"name": "electrical", "method": "convert", "inputs": {
      "value": {"from": "drive", "field": "input_W"}, "source": "W", "target": "kW"
    }},
    {"name": "drive", "method": "drive_power", "inputs": {
      "flow_m3_s": 0.02, "pressure_Pa": {"from": "pressure"},
      "efficiency": 0.8, "motor_efficiency": 0.9
    }}
  ]
}
```

This example uses an incompressible duty with the given pressure rise. Include real losses and governing cases. For conservation checks `eng.balance([[5,"kW"]],[[3000,"W"],[2,"kW"]],unit="W")` reports the residual and tolerance. Include actual storage and losses in the appropriate units.

Use `notebook(section="trace",key="graph:duty:electrical")` for ancestors or `downstream=true` to inspect affected results. Scope and source version separate caches. Automatic memory offers mix scoped and root notes with active observations. Check their status before relying on them. A retrieval or a model claim cannot certify a design. Use `io.incremental(stages,inputs,previous)` in Python for the same pure stage logic. Previous results must come from trusted task storage. Arbitrary Python, external engines and writes are never automatically replayed.

## Trace required evidence to output

Attach a delivery mapping when recording a mandatory requirement that must appear in a register. The following object belongs inside a bound with a unique source quote. Replace every example field with actual source and template values.

```json
{
  "delivery": {
    "output": "results.zip",
    "file": "constraints.xlsx",
    "sheet": "Limits",
    "clause": "3.2.1",
    "columns": {"Source": "document", "Section": "clause", "Max": "max", "Units": "unit"}
  }
}
```

The active task checks the source excerpt, then independently reopens the final output through its read-only artifact check. The mapped fields must match in one row. Exact field mappings apply to the supported file or root ZIP member. Use explicit choice of compound identifiers where needed. Without a mapping, automatic PDF checks are advisory. They inspect numbered sections and compact classification codes in machine-readable text under a page budget. Scans, unusual layouts and references split between pages require further inspection. File completeness and governing interpretation still require independent review.

For cross-file comparisons in the task Python cell, supply one-to-one keys and explicit units. Duplicate keys, missing rows or unit mismatches fail the check.

```python
from smater import verify
report = verify.audit(archive, {"joins": [{
    "left": {"file":"loads.json", "id":"asset", "field":"power", "unit":"kW"},
    "right": {"file":"schedule.csv", "id":"tag", "field":"draw", "unit":"W"}
}]})
assert report["ok"], report["errors"]
```

## Review, budget and measurement

Read the cursor from each page. Maximum 30 items per request with a 4,900-byte row budget. A compact index does not certify coverage. On a verified revision, only full reading progress with unchanged source digests and an identical checklist is reusable. Reopen and recompute from the new artifact each time. The reviewer still supplies every witness and complete goal coverage. A changed source or checklist invalidates reading progress.

The ordinary exploration threshold protects up to four calls within the configured ceiling. A specific, independently evidenced REVISE releases that holdback once. No credits are added to the underlying budget. It is a soft reserve, so extended reviews and already issued calls can still consume capacity. Preview priority is up to 3,584 bytes per Python diagnostic when the transport has space. Large batches still share the available envelope.

Run `python -B -m examples.efficiency /path/to/attempt` against an offline attempt. Compare decisions, job requests, recall-only turns, bytes and actual telemetry separately. Missing provider measurements remain null. There is no guaranteed decision target.


See [Document tools 2.2](DOCUMENTS-22.md) for indexed sources, schedules, report generation and release checks.
