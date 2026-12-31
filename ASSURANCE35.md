# Smater 3.5 | Source review and scenario verification

## P0  Keep a register tied to its sources

Use the same reviewed records for generation and readback. Keep a separate inventory of expected obligations. The solver can miss obligations even when all its own inputs are documented.

```python
from smater import trace, project
g = project.discover(paths, goal=goal)
ledger, queue = trace.Ledger.discover(g, decisions=decisions)
# Start with decisions = {}. Review queue["review"], then rerun with accumulated decisions.
# Each decision is keyed by id and includes revision, quote, reason and either
# exclude=True or role, scope and value. Inspect partial sources manually.
assert not queue["partial"] and not queue["remaining"]
ledger.write(sheet, columns=(1,2,3,4,5), first=2)
# Save the workbook and build the final archive before readback.
audit = ledger.closeout(archive, member, sheet=sheet.title, required=required_ids)
assert audit["ready"], audit
```

Columns mean role, document, clause, value and scope. Supply identical column mappings and first row on both calls. Only write to designated template cells. For an individual premise use ledger.add(key, path, clause, value, role=..., scope=..., quote=...). Specifying page checks the quotation there and leaves clause attribution to the reviewer. For an adopted standard use "Standard 12 via Local Basis" when the local authority names that exact standard. Confirm editions independently.

## P1  Carry evidence through the recursive program

Attach evidence IDs to operations at definition. Use ledger.capture(graph, ids, scope=..., confirm=review, runs=[result]) with an evidence.scan graph to include inherited dependencies. Confirm inferred roles, units or clauses with reasons. Use ledger.derive(key, value, inputs=[...], role=..., scope=..., authority=..., clause=..., method=..., check=...) for a calculation with a separately reconstructed check. Pass runs to closeout as well. Regenerate after any source revision.

## P2  Check every design case

Use PROGRAM.independent(goals, designs, cases, reference=ref, objective=cost, accept=passes) for finite candidate searches. Designs and cases map distinct input names to [number, unit] pairs. ref(inputs, case) returns named quantities such as {"power":"10 kW"} using an independent method. passes(values, case) checks limits. cost(parameters, values_by_case) returns a finite scalar to minimize. Inspect ready, best and errors. A rejected candidate can stop on its first failing case.

For external solvers use trace.compare(expected, reported) with rows keyed by (case, entity), each containing fields with explicit units. Use trace.conflicts(entries, aliases) to resolve named issues and reject collisions. Review unsupported units manually.

These checks cover declared inputs and reviewed sources. They cannot establish whether the reference method is independent, the design is globally optimal or the source set is complete. Keep the original source and review records with the run. Use the separate grader only after sealing.

## Computed results beside a cited method

Pass a formula to derive when the template requires a calculated value in the same row as the method citation. For example, with two direct inputs named Pressure and Ratio, use formula="[Pressure]*[Ratio]" and supply the independently computed check. The saved value includes the expression and units. The register checker reconstructs it with the restricted arithmetic interpreter and rejects missing, ambiguous or unsupported premises. Direct input roles must be unique and each must contain one quantity. This mode does not verify the governing method, the appropriateness of constants or the applicability of a design standard. These rows stay subject to review and cannot satisfy missing source obligations.
