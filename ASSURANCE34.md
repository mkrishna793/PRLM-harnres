# Smater 3.4 – evidence for calculations and registers

## P0 – Read the governing source

Use project discovery and precedence first. Run `evidence.scan(paths)` on applicable files, including schedules. Inspect `partial`. Each candidate keeps a revision, exact path, excerpt, location, and a specific equation or column role. Use `evidence.select` for small pages. A clause containing a unit-bearing bound can also carry a coefficient. The independent register review surfaces potential missing coefficients as leads.

## P1 – Bind decisions to reusable operations

Pass `evidence=[fact_id]` into `Program.define`. Input dictionaries can carry `ref=fact_id`. The program propagates IDs through named ports, calls inside expressions, accepted offers and cached runs. A reference must be a current fact ID for evidence auditing. Keep independent obligations in a separate list even when they never govern a calculation.

## P2 – Read the final deliverable back

```python
from smater import evidence as e, workflow
g = e.scan(paths)
print(e.select(g, kind="cell", query=term))
# After examining the original, record the exact interpretation by ID.
confirm = {fact_id: dict(role=role, clause=clause, reason=source_readback)}
rows = e.register(g, required, runs=[result], confirm=confirm)
# Populate the prescribed template and create the archive.
report = workflow.closeout(g, archive, member, sheet=sheet, required=required,
                           runs=[result], confirm=confirm, aliases=document_to_path,
                           columns=(1,2,3,4), first=2)
if not report["ready"]:
    print(report["action"], report.get("repair"))
```

Columns map to source, clause, value with units and role. Supply a separate role for each obligation. Preserve the original calculation if a secondary capacity has to be documented. Readiness covers only selected facts. Inspect unselected candidates and run separate applicability and physics checks. Repeated headers, image-only pages, multi-line formulas, complex merged tables and uncommon units require manual inspection. PDF headings are inferred by position. The SDK requires explicit review of these interpretations. It cannot independently prove the model selected every obligation. Use fresh sessions when changing SDK versions. Prior operation snapshots remain version-bound.
