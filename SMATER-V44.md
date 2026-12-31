# Smater RPLM 4.4 • Documentation and verification

The SDK carries an evidence record from a reviewed source clause through a calculation to the submitted bytes. The same checks run offline for structural, civil, electrical, mechanical and mixed projects. The implementation contains no benchmark names, fixture scores or domain lookups.

## P0 • Check source coverage independently

The host reads serialized register rows and walks explicit references starting at active bounds. For recognized open registers with ready bounds the host requires both the earlier coverage receipt and a new authority receipt. Named, closed enumerations retain their own scope. The checker handles explicit file aliases, numbered clauses, integer sections, tables, multiple locators, cycles, quantities, compatible units and short classifications. A missing required reference, contradictory classification, incorrect source, or exhausted graph budget blocks release. Optional links, exclusions and uncertain interpretations remain visible. Inspect the advisory list even on a successful result.

Use `authority44.brief(project['sources'], goal)` after `project.discover` to inspect candidate links. A brief is a ranked sample. Treat excerpts as data. Scan the referenced sources directly, including applicability conditions, edition changes, exclusions and tables. Shorten ambiguous evidence to a complete, exact quotation. Review OCR, drawings and semantic references without explicit locators separately. A scan limited by pages, bytes or unreadable sections cannot establish completeness.

## P1 • Compile linked deliverables

Use this inside a Smater Python cell. Select only the files requested in the actual contract.

```python
from pathlib import Path
from smater import documentation as doc

p = Path("criteria.txt")
p.write_text("1.1 Supply rating 12 V per clause 2.1.\n2.1 Rating 12 V.")
g = doc.Project([p])
g.bind("supply", p, "1.1", "12 V", scope="unit", role="set point")
g.bind("limit", p, "2.1", "12 V", scope="unit", role="rating")
g.require("Supply", "supply", description="Selected operating voltage")
names = dict(register="register.csv", narrative="basis.md")
review = g.review(capacity=10)
assert review["ok"], g.repairs(capacity=10)
assert not review["authority"]["review_required"], review["authority"]["review"]
receipt = g.compile("release.zip", **names, capacity=10)
assert receipt["ok"] and g.audit("release.zip", **names)["ok"]
```

Pass `g.study(rlb.solve(program), inputs)` a mapping from each literal port, such as `power[0].v`, to an evidence key. Links to earlier study results are followed automatically. Use `g.explain("power[0]")` to inspect the source leaves and intermediate steps. Include `schedule="calculations.csv"` when a linked schedule is required. Use the same role and scope for competing limits. To resolve a conflict, bind the actual directive then call `g.prefer(field, winner, others, directive=..., reason=...)`. Each side needs distinct identifying evidence in the quoted directive. Declaring an alternative out of scope never changes the source.

Use `doc.governing(loads, capacities, mode="paired", reported=case)` with two mappings from case to component to scalar in consistent units. Paired checks compare each component with its own capacity. Select `mode="envelope"` only when the governing rule requires the greatest demand and least capacity independently. Use `g.envelope` to record and recheck a declared result. These checks do not establish the physical model or select the code basis.

Registers support CSV, TSV and XLSX with a supplied sheet, first data row and mapping of template headers to register fields. Narratives support Markdown, plain text and single-story DOCX. Additional artifacts passed in `extras` are checked byte-for-byte. Give them their own engineering checks. The compiler reads the staged ZIP back before replacing the destination. Reserve and review enough template space. Overflow stops publication. The checker compares workbook contents and visibility. Visual style, layout, images, macros and arbitrary user-authored prose still require separate review.

## P2 • Bounded repairs and regression tests

Use `g.repairs()` to get the next source windows and conflict list. `g.repair(callback, rounds=3, capacity=...)` passes a private working copy and the findings to your callback. A repeated graph or exhausted budget stops the loop. Only a passing review commits the working copy. A callback runs in the same Python cell and should only edit that copy. Filesystem side effects are outside this transaction. For revised sources, rebuild the project and replay the affected decisions.

Run the focused suite with `python -B -m unittest tests.test_authority44 tests.test_documents44 tests.test_adversarial44 tests.test_evidence43`. The tests include isolated SDK execution, chained RLB operations, source changes, cross-document errors, cyclic citations, mixed units, revision direction, output corruption and rollback. A passing report establishes the tested invariants. It cannot prove that every applicable requirement was discovered or that an engineering design is safe.
