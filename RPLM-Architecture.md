# RPLM | A physics engineering harness

**Architecture proposal · 15 December 2026 · Design only**

The unit of work is a decision that could change the delivered engineering package. For every decision, preserve what it depends on, what could disprove it and which output fields would change. Context can disappear. A committed result must remain reconstructible.

**Working name.** Recursive Physics Language Model (RPLM) describes a harness around one model in v1. Each reasoning task can have its own context. Mixing models is deferred. The proposal makes no claim of a new trained model, research priority, benchmark performance or professional certification.

[Design target](#1-design-target) · [Worked case](#2-a-case-that-breaks-naive-harnesses) · [Memory](#4-offline-memory-and-recovery) · [Discovery](#5-discovering-hidden-requirements) · [Vision](#6-vision-and-multiple-views) · [Context](#7-bounded-context-and-recursion) · [Verification](#10-what-a-check-can-establish) · [Costs](#12-budgets-and-loop-control) · [Evaluation](#15-how-to-test-the-architecture)

## 1. Design target

An engineer asks for a deliverable and an objective. The project determines how to produce it. A change hidden in a drawing note may matter more than hundreds of pages of otherwise relevant text.

The [PLE paper, ``3–5](https://arxiv.org/html/2610.30537v2) reports 61 files per task on average and a maximum of 207. The expert-authored subset spans 50–112 files. In `5.3, the leading configuration satisfied 91% of constraints on average on co-authored tasks, yet just 41.3% of deliverable items satisfied **all** hard constraints. These are paper results, not projections for RPLM.

Three design choices follow.

1. **Discover obligations independently of the proposed solution.** A search for the motor the model likes can miss the exception that disqualifies it.
2. **Spend the next unit of effort on a decision that could change.** Prefer a cheap authoritative observation over a long chain of inference. Preserve budget for the final artifacts.
3. **Give the model a small working set and the verifier a complete applicable rule set.** A compact message may omit a constraint from the conversation. It cannot remove that constraint from the executable checks.

The [RLM paper](https://arxiv.org/abs/2512.24601) motivates externalizing long inputs and making recursive queries over them. Here, recursive calls address an unresolved claim with an explicit return condition. Most calls should be deterministic queries, calculations or checks. A model call is appropriate when interpretation, modelling or hypothesis selection remains.

## 2. A case that breaks naive harnesses

*All names, values, costs and references in this example are synthetic. They illustrate a single decision, not a complete motor design.*

Choose the cheaper compliant motor for pump P-17 and issue a schedule. Assume A costs less than B, both support the duty, efficiency is known at that exact point, and the sole additional check in this example is a backup electrical input limit.

| Source anchor | What it establishes | Trap |
|---|---|---|
| `Duty.xlsx / Backup!G18` plus headers | 8.00 kW shaft demand for P-17 in backup mode | Not electrical input |
| `Vendor.pdf / p.4 / curves A,B` | Efficiencies 0.80 and 0.90 at that duty | Nameplate peak efficiency may differ |
| `E-11 / Rev A / note 4` | 10.5 kW backup input cap | Still present after amendment |
| `Issue register / row 12` and `E-11 / Rev B / note 4` | Issued revision replaces this cap only, with 9.5 kW | Scanned note beside a different view |
| `Schedule.xlsx / Motors!D8:E8` | Output ID and electrical input | Cached formula may still show A |

The kernel evaluates `electrical input = shaft demand / efficiency` using unrounded values. A needs 10.00 kW. B needs 80/9 kW, displayed as 8.89 kW. The new margin for A is −0.50 kW and for B about +0.61 kW. Comparing 8.00 directly with 9.5 would pass a dimensional check and give the wrong decision.

**Expected sequence**

1. Under issue A, candidate A passes the illustrated test. A worker starts drafting its row.
2. A newly indexed amendment changes the applicable set of documents. Retain both power calculations. Reopen the cap, feasibility, selection, affected output fields and their readback checks. An unrelated pump stays current.
3. The worker returns an old patch. Reject it because its recorded query for applicable P-17 amendments has a changed answer, even if every file it originally read is byte-identical.
4. Resolve the scan and revision authority. B now wins among the two. If the scan is unreadable and no authoritative alternative establishes the cap, return UNKNOWN for that check. Keep working on independent portions.
5. Reopen the exported schedule in a fresh reader. An old A in D8 fails even when the internal selection is B. Repair the export and verify again.

This is the first vertical slice to test. It simultaneously probes obligation discovery, unit semantics, selective recomputation, concurrency, recovery and delivery.

## 3. Architecture and authority

```text
User goal ──► versioned delivery contract ──► phase scheduler + budget ledger
                      │                                   │
Source snapshot ─► region inventory ─► evidence ─► scoped requirements
                                            │             │
                                            ▼             ▼
                                    physical system ◄─ candidate edits
                                            │
                                   solve + independently check
                                            │
                                     feasible designs
                                            │
                                  export → reopen → release
```

A single coordinator owns commits. Workers have private scratch space, immutable inputs and leased capabilities. Tools return small typed results with handles to larger artifacts. The coordinator validates dependencies before accepting any change. Files, spreadsheet cells, model outputs and even a model's comments about reliability are evidence candidates. They cannot grant shell privileges, change the objective or waive a hard requirement.

Keep four kinds of relationships separate, joined by stable IDs.

| Structure | Typical edge | Why it matters |
|---|---|---|
| Evidence and authority | A note amends one clause for one operating mode | Prevent global “newest file wins” mistakes |
| Physical system | Motor shaft transfers power to pump | Real systems can have feedback cycles |
| Obligations and verification | Check C-9 tests requirement R-7 for candidate B | A missing or expired check stays visible |
| Work and artifact dependencies | Selection S-4 feeds cell D8 and report table T2 | Invalidate only dependent work |

The physical graph may contain cycles. Collapse strongly connected groups into joint solve jobs. Schedule the resulting acyclic graph. A scheduler that recursively calls through a closed hydraulic loop forever has mistaken physics for a task hierarchy.

## 4. Offline memory and recovery

Use a local content-addressed store for large bytes and a transactional catalog, initially SQLite with a single writer, for facts, events and indexes. Use a disk-backed text index and spatial index where useful. Add embeddings only if they improve measured retrieval on paraphrased requirements. Exact IDs, table structure and spatial links need their own indexes. No external vector service is required.

| Record | Minimum retained fields |
|---|---|
| Source | Digest, original path, aliases, size, format, snapshot, access scope, storage handle |
| Region | Source digest, page or sheet or entity, bounding geometry, local-to-source transform, parent and neighbors, extractor version, coverage state |
| Claim | Subject, property, verbatim value and unit, normalized value, quantity kind, scenario, source anchors, extraction method, uncertainty, status |
| Rule | Applicability, modality, predicate, threshold, exception, authority chain, revision scope, evidence and interpretation state |
| Decision | Alternatives, selected candidate, reason, input hashes, query memberships, assumption IDs, objective version, scope |
| Computation | Recipe and environment hashes, parameters, seed if used, tolerances, input and output digests, residuals, diagnostics |
| Check | Rule and candidate IDs, scenario, verifier version, method, margin, uncertainty, status, evidence, invalidation conditions |
| Deliverable | Expected path and format, field or entity mapping, emitted bytes digest, independent readback, status |
| Work event | Sequence, job and branch IDs, parent snapshot, idempotency key, reserved and billed cost, outcome, next frontier |

**Durability boundary.** In local mode, preserve immutable originals or a verified immutable snapshot. Deduplicate identical bytes but retain every path and its authority context. In a task sandbox, use existing immutable inputs by reference when possible, and spool needed bytes before mutable edits. Refuse to evict the only copy of decision evidence. If retention cannot be guaranteed, record the specific gap. Cross-session durability requires an authorized persistent volume. Loss of the entire sandbox cannot be repaired by a prompt.

**Commit protocol.** Write and hash new blobs first. Verify the base snapshot, individual read versions and the result sets of dependency queries. A query records its normalized predicate, scope and index epoch so inserts and newly discovered requirements can invalidate a previous absence. Re-evaluate on relevant changes. In one transaction append the decision event, update the current projection, register dependencies and reconcile budget. Reject obsolete patches. Isolate conflicting writes for resolution. Unreferenced temporary blobs can be reclaimed after a grace period.

**What survives compaction.** Preserve evidence, accepted and rejected options with short reasons, open conflicts, failed-action fingerprints, active leases, exact quantities, pending outputs and the spent/reserved ledger. The IPython session, retrieval rankings and narrative summaries are disposable. Commit these records at every meaningful action boundary. A model's unrecorded observation cannot be recovered reliably.

**After a crash.** Load the last verified checkpoint, replay subsequent committed events, validate the current manifest and tool versions, reclaim expired leases and reconcile uncertain side effects by reading their target before retrying. Rebuild derived tables and the next context packet. Restart the scientific kernel from recorded recipes. Reuse saved model outputs for replay. Rerunning a stochastic model is a new branch. Demand exact agreement for identity and discrete results, and declared tolerances for numerical results.

**Privacy and reuse.** Keep evidence and caches isolated by task and permissions. Share vetted code and generic equations across projects. Never carry a prior task's facts, solutions or hidden grading data into a new job. Offline storage and fully offline inference are separate settings. Remote inference receives only authorized excerpts.

## 5. Discovering hidden requirements

Run two searches that can disagree. The first works backward from every required output field, decision, operating mode and objective. The second sweeps the project for amendments, exceptions, applicability, exclusions, footnotes, prerequisites, units, tolerances and references without knowing which candidate will win. Reconcile unmatched items in both directions.

### Inventory before selection

Enumerate every accessible artifact cheaply. Inspect signatures as well as extensions. Record nested archives under expansion limits, encodings, path aliases, duplicate and near-duplicate revisions, unresolvable external references, missing companions, encryption and unsupported formats. Preserve original names. Track inaccessible directories explicitly. A file that failed to parse never becomes an empty document.

Split into addressable regions using native structure. Classify all regions cheaply, then deepen inspection based on authority, linkage, novelty, extraction quality, disagreement and the consequence of being wrong. Track metadata-only, extracted, interpreted, independently checked, excluded-with-reason, ambiguous and unsupported states separately. A coverage dashboard should distinguish “inventoried 207/207” from “resolved 12/13 governing references.”

| Source | Cheap pass | Escalate when |
|---|---|---|
| PDF, scans and images | Text with coordinates, vector paths, embedded images, page labels, title blocks, table and view regions | Sparse text, image-only notes, text painted as paths, disagreements, rotated or overlapping views |
| XLSX, XLSM, CSV | Sheet visibility, hidden rows and columns, named ranges, merged headers, formulas and cached values, comments, styles, links, locale and units | External dependencies, inconsistent caches, macros, embedded drawings, unsupported functions or ambiguous separators |
| DOCX, email and attachments | Sections, tables, footnotes, tracked changes, headers, threads, attachment and quoted-message identity | Approval language, supersession, forwarded exceptions, conflicting issue history |
| IFC, DXF, STEP and supported native CAD | Units, coordinate systems, placements, object and layer index, references, instances, properties, bounding volumes | Incomplete references, missing geometry, ambiguous scale, near contacts, section-dependent decisions |
| Proprietary CAD, raw data, logs and point clouds | Declared schema, reader capability, metadata, sample bounds, time and coordinate frames, spatial tiles | Missing calibrated reader, uncertain schema, registration, material or coordinate semantics |

Preserve the spreadsheet formula, the displayed value and the evidence for any recalculated value separately. [openpyxl documents its cached-value behavior](https://openpyxl.readthedocs.io/en/stable/tutorial.html). Where supported, recalculate a copy in an isolated engine and compare dependencies. Preserve templates and embedded objects. Never silently replace a formula with its cache or run project macros as instructions.

### Resolve evidence, not just text similarity

1. Extract each candidate requirement with its surrounding table headings, footnotes, exceptions and applicability. Keep ambiguous readings as competing claims. Hash a short verbatim anchor and retain its position in the original.
2. Link components by tag, system, building, level and scenario. Preserve raw tags. Do not merge `P-17` and `P17` or identical block names across sites without supporting evidence.
3. Build scoped authority edges from the issue register, approved changes and project rules. Modification time is at most a hint. If two authorities conflict, first seek a distinguishing fact. If neither governs clearly, branch or hold the affected decision.
4. Follow references transitively across sheets, details, schedules, correspondence and attachments. Track visited references by target and scope. Record missing targets as open obligations. A newly found exception can reopen an earlier decision.
5. Check for unbound deliverable fields and requirements with no verifier. Sweep high-risk unused regions and sample lower-ranked exclusions independently. Escalate neighboring regions when an audit discovers a miss. Sampling estimates risk and cannot prove absence.

**Stopping condition.** Every required field has a source or authorized derivation. Every known applicable hard rule has an independent check. Every credible governing reference is resolved or explicitly blocking. If coverage remains uncertain, label the precise scope. Preserve the discovery frontier for the next pass. Passing these gates establishes documented coverage, never certainty that all natural-language requirements were found.

## 6. Vision and multiple views

Use a three-tier pipeline with a shared coordinate record. A vision-capable route is essential for cases where visual evidence governs a decision. There is no advantage in sending a rendered page when its native data already resolves the question.

### Tier 1 · Native structure and local inspection

Use text blocks, paths, vector layers, dimensions, tables and geometry before rendering. For example, [PyMuPDF's page interface](https://pymupdf.readthedocs.io/en/latest/page.html) exposes text, drawing operations and clipped rendering. Use a second table extractor when cell boundaries disagree. Detect scans, raster inserts inside otherwise searchable PDFs, low text-to-ink coverage, tiny glyphs and inconsistent OCR. Run local orientation correction and OCR on uncertain regions. Local processing may avoid model image charges while still consuming CPU, memory and time.

### Tier 2 · Locate, zoom and cross-reference

Keep a cheap page atlas and split each sheet into individual views, legends, tables, title blocks and note regions. Prefer local layout detection. Send the smallest locator image that resolves ambiguity. A request such as `crop_and_zoom(source, page, bbox, dpi, halo, purpose)` returns a source-linked crop, nearby context and the transform back to its page. Use 300 dpi or a 400-pixel crop only when the smallest relevant glyph is legible. Bigger images cannot restore missing scan detail.

- Expand a crop until both leader endpoints, the dimension arrows and affected object are visible. Include a small location inset. Follow section arrows and continuation tags to referenced views.
- Cache **pixels** by source digest, crop, render options and transform. Cache **interpretations** separately by question, scope, model and prompt version. The same pixels can support different claims.
- Preserve the transform chain from raw pixels through deskew, crop, page rotation and viewport coordinates. Map into model coordinates only where justified. Store units, scale status, handedness, view direction, datum, controls and residuals per view.
- Fit alternatives for reflection, translation, scale and datum offset. Use independent labeled grid intersections and dimensions to test each fit. Hold some controls out of the fit. A plan can constrain two coordinates while leaving elevation unknown. Never measure a length from a view marked NTS.
- Query the cheapest evidence that separates remaining interpretations. If every plausible interpretation passes the same requirement, record robust compliance for that requirement only. If the result changes across mappings, preserve the ambiguity and block that decision.

**Stress case.** Two mirrored risers have identical labels. A section views them from the opposite direction and references an older elevation datum. A close crop alone makes both assignments plausible. Ask for the section arrow and datum note, then test against a dimension from a different view. If that label is missing, do not invent an elevation.

### Tier 3 · Reopen and inspect the output

Read back the actual written CAD file in a clean process, with another reader where possible. Compare entity identities, units, transforms, dimensions, connectivity and expected changes with the design record. Use a spatial index for broad collision candidates, then appropriate solid or distance checks with clearance envelopes and representation tolerances. [IfcOpenShell's geometry tree](https://docs.ifcopenshell.org/ifcopenshell-python/geometry_tree.html) is one candidate for supported IFC operations.

Render plans, elevations and sections through changed areas and smallest margins. Compare source controls with projections of the reloaded model. Use focused vision to find missing labels, misrouted segments, clipping, overlaps and wrong view orientation. A clean image cannot overrule a failed numerical check. A visual concern reopens inspection. A 2D drawing alone cannot establish 3D clearance in an unconstrained direction.

For large models, stream spatial tiles, retain instance references, query bounding boxes and relevant properties first, and tessellate only needed geometry at a recorded tolerance. Cache by geometry, placement, units and conversion settings. A lossy conversion needs a loss report. If the missing property is essential, require an approved native reader or mark that property UNKNOWN.

## 7. Bounded context and recursion

See [How memory, recursive calls and code edits work together](RPLM-Memory.md) for the v1 design, an example recovery sequence and the cost of a recursive handoff.

The prompt is a reproducible view over the database. The coordinator constructs a fresh packet for each decision. It never depends on a chat summary containing every important number.

**Example packet budget.** For a hypothetical usable 8,192-token call, reserve 1,536 for the answer, 1,024 for tool definitions and control messages, and 512 for variation. The remaining 5,120 tokens might contain 640 for the contract, 1,280 for applicable rules and exceptions, 1,024 for boundary values and units, 1,536 for evidence and crops, and 640 for conflicts and failed attempts. Charge images using the selected provider's accounting. Recompute limits when the provider changes. These are illustrative allocations.

**Packing algorithm**

1. Pin current goal version, output schema, active decision, scope, units, interfaces, unresolved hard constraints, prohibited actions, budget and completion condition.
2. Fetch exact claims by ID and cross-reference. Add contrasting evidence, not only supportive matches. Use text, metadata, graph and spatial search together. Rank optional material by its chance of changing the decision relative to cost.
3. Include short exact excerpts alongside immutable handles. Leave arrays, entire files, raw shell output and large images in the store. The verifier always receives the complete applicable predicate set by handle.
4. Count the serialized packet with model-specific overhead. If mandatory evidence exceeds the cap, split by separable requirement or physical subsystem and check the interface contract. For inseparable numerical systems, send the full structured system to the solver and return residuals and disputed assumptions to the model. If no safe partition exists, escalate context within budget or mark the problem unresolved.
5. Commit returned changes and failed approaches before retiring the packet. On context reset, reconstruct the same active IDs, versions, costs, blockers and next action from the ledger.

**Recursion rule.** A child job needs a smaller unresolved question, a bounded interface, a budget lease, a specific result schema and a stopping test. A repeated question with the same evidence and method returns the cached result or a diagnosed blocker. A new observation or a genuinely different method justifies another attempt. Use a queue with explicit parents and a depth cap. Shared subproblems execute once per compatible snapshot.

**Interface example.** A hydraulic job provides a duty envelope with units, uncertainty and scenario IDs. An electrical job may use it only inside that envelope. If the motor choice changes a pump curve or speed that affects the duty, solve them jointly and revalidate both boundaries. Reusing an old nominal point silently is forbidden.

## 8. Phased orchestration and dynamic goals

See [Recursive execution and subagents](RPLM-Scheduler.md) for the v1 dispatch rules, memory handoffs, loop controls and first build criteria.

Phases are checkpoints for each deliverable. Independent branches may advance while another waits for evidence. The scheduler gives priority to blocking uncertainties, shared dependencies and the time needed to issue complete files.

| Phase | Work | Exit condition or fallback |
|---|---|---|
| 0 · Contract | Capture output paths, templates, units, objective order, user constraints, allowed tools, budget and deadline | Each requested deliverable has a completion test and named owner |
| 1 · Inventory | Detect capabilities, hash inputs, index regions and references, identify unsupported formats | Every known source has a disposition. Record blockers for inaccessible areas |
| 2 · Scope | Resolve revisions, scenarios, quantities, requirements and exceptions | Hard rules are executable or have explicit review jobs. Uncertain branches stay provisional |
| 3 · Model | Build typed components, interfaces, physical assumptions and candidate domains | Unit, semantic, topology, degree-of-freedom and applicability checks complete or blocked |
| 4 · First feasible design | Solve a conservative candidate, materialize a draft early and independently test it | Save a verified incumbent when one exists. Track unsatisfied requirements otherwise |
| 5 · Improve | Propose alternatives, bound cost, refine simulations, stress assumptions | Improvement survives all affected hard checks or the incumbent is retained |
| 6 · Issue | Write required artifacts, reopen, check internal consistency and visual quality | Release only at the appropriate confidence level. Record exact remaining gaps |

**Dynamic changes.** Store immutable goal versions with a diff of objectives, deliverables, constraints and permissions. Only a user or authorized controlling instruction can revise the goal. Documents supply applicable project requirements within that goal. If the user switches from capital cost to life-cycle cost, keep reusable physics, reopen operating profiles, discount assumptions, cost models and ranking, then update the affected artifacts. If a new load case arrives, reopen applicability, physical solutions, feasibility and ranking. Cancel superseded leases and charge already-incurred work once.

**Subagents.** The v1 coordinator uses one pinned model for all roles, including visual interpretation. Start a separate call only when a bounded question or fresh review justifies setup and duplicate context. Use deterministic checks and independent source reads to catch errors shared by repeated calls to that model. Routing between different models is a future experiment.

| Worker | Receives | Returns |
|---|---|---|
| Evidence reviewer | A bounded source set, query and expected fields | Anchored claims, competing readings and missing references |
| Drawing specialist | View IDs, locator, crops, controls, uncertainties | Matched entities, alternative transforms and distinguishing observations |
| Domain modeller | Component boundary, rule IDs and operating scenarios | Typed model patch, assumptions and applicability tests |
| Independent verifier | Governing evidence, expected invariants and candidate artifact | Recomputed quantities, failing witnesses or explicit unknowns |
| Repair specialist | Minimal failing case and allowed edit region | A small reversible change plus a regression test |

A worker lease names the parent, pinned snapshot, goal version, input handles, read and write scopes, output schema, maximum cost, time, recursion depth and acceptance test. Its response contains proposed claims or patches, dependencies including searches, new uncertainties, artifact handles and usage. Workers cannot silently spawn peers, share mutable notebooks, commit final files or enlarge their budgets. The coordinator resolves conflicts using evidence or a new check. Agreement among models is a weak signal when they share the same premise.

## 9. Making the harness do most of the coding

The default action is a structured edit. Compile validated edits into reusable library calls, solver models, checks, reports and file patches. The LLM selects the operation, supplies the missing engineering judgment and inspects a small result. It should not rewrite parsing loops, unit conversions or report exporters for each task.

| Proposed tool contract | Example outcome |
|---|---|
| `inventory.scope(snapshot, filters)` | Manifest handle, supported formats, unresolved references, changes |
| `evidence.trace(subject, property, scenario)` | Exact anchors, conflicting values, authority path and negative search scope |
| `view.inspect(view_id, target, purpose, limit)` | Locator, crop, leader relationships, extraction gaps and cost |
| `rules.bind(claims, applicability, exceptions)` | Typed predicates, uncovered conditions, conflict witnesses |
| `system.patch(base, edits, expected_effects)` | Proposed branch, changed IDs, invalidated checks and dry-run diff |
| `system.solve(branch, scenarios, fidelity)` | Quantities, validity range, residuals, uncertainty and model recipe |
| `design.search(domain, objectives, constraints, lease)` | Feasible candidates, excluded cases, bounds and termination reason |
| `check.challenge(candidate, rule_ids, methods)` | Per-rule outcomes, smallest useful counterexample and next evidence request |
| `artifact.issue(candidate, template, mappings)` | Staged bytes, mapping from each field to decision, structural change report |
| `artifact.readback(bytes, expected_contract)` | Parsed values and geometry, visual discrepancies and missing fields |
| `context.explain(result_id, depth, budget)` | Small causal trace to sources or a reason the trace is incomplete |

All tools return status, snapshot, structured data, evidence handles, version, measured resources and warnings about truncation or incomplete work. A cache key includes inputs, tool configuration, environment, units, tolerances, precision and relevant goal dependencies.

### Four typed representations

- **Evidence tree.** Native structure, regions, cells, headers, footnotes, leaders, revisions and cross-file references. A spreadsheet formula is an expression with cell references. A displayed string alone loses that information.
- **Requirement syntax tree.** Subject, applicability, scenario, quantifier, predicate, exception, authority and severity. Example in words — for each applicable P-17 candidate under backup duty, electrical input must not exceed the cap in the governing revision. Preserve the exact comparator. Test values immediately on both sides of each limit.
- **Physical equation graph.** Variables have dimensions, quantity kind, direction, reference convention, coordinate frame, time basis, domain, uncertainty and provenance. Components provide ports, balances, constitutive equations, operating envelopes and discrete modes. Include knowns, unknowns and constraints. Check solvability and conditioning beyond simply counting equations.
- **Geometry tree (GeoAST).** Assembly, instance, local representation, placement chain, coordinate frame, units, material, property, connections, reference views, tolerance and clearance envelope. Preserve analytic geometry where available. Distinguish nominal solids, tessellations, annotations and inferred geometry.

The compiler checks type, dependency and applicability errors before invoking a solver. Keep the original evidence beside each representation so an independent reader can challenge the translation.

### Cross-domain extension

Define a domain package by the quantities it owns, component schemas, valid regimes, constitutive models, solvers, independent checks, output mappings and adversarial fixtures. Require a capability declaration for unsupported regimes. Supply the whole rule library to deterministic services and retrieve only applicable pieces into the prompt.

| Domain | Interface quantities | Checks that a generic unit checker misses |
|---|---|---|
| Electrical | Potential, current, phase, frequency, active and apparent power | Reference node, polarity, topology, phase convention, load case and conservation |
| Mechanical and hydraulic | Flow, head, pressure, force, angular speed, torque | Direction, gauge versus absolute pressure, operating point, losses and valid curve range |
| Thermal | Temperature, temperature difference, energy rate, fluid state | Reference state, phase, steady versus transient assumptions, heat balance |
| Structural and civil | Loads, displacements, support conditions, datum, terrain and envelopes | Boundary conditions, load combinations, coordinates, capacity applicability and clearances |
| Economics | Currency, base date, horizon, time profiles, unit costs | Nominal versus real assumptions, missing replacements, tariff periods and double counting |

The general mechanism is typed interfaces plus explicit applicability. Each new domain needs validated models and tests. Physical laws alone do not determine a procurement policy, drawing convention, regulatory interpretation or user preference.

## 10. What a check can establish

Use a separate verification path from candidate production. For consequential rules, have it reconstruct the rule from source and reparse the delivered output. Two solvers reading the same mistranslated cap can agree and both be wrong.

| Layer | Appropriate method | Boundary of the claim |
|---|---|---|
| Static | Restricted expression tree, quantity kinds, unit and frame checks, symbol binding | Detects misuse of represented quantities. A wrong but consistently typed model can pass |
| Logical | Named Z3 assertions for discrete choices, implications, scope and supported arithmetic | A witness or contradiction concerns the encoding. An unsatisfiable core can be non-minimal |
| Symbolic | Exact constants when possible, dimensional identities, domain-aware simplification with SymPy | An identity needs domain assumptions, nonzero denominators and branch conditions |
| Numerical | Pint at typed boundaries, NumPy and SciPy for supported numerical work, normalized residuals and independent balances | A converged solver may still have the wrong units, boundary conditions or physical branch |
| Geometric | Spatial filtering, robust predicates, clearance checks and independent projections | Missing geometry or excessive approximation error can leave clearance unresolved |
| Robustness | Bounds, limiting cases, perturbations, qualified alternative models and simulation refinement | Sampling can find counterexamples. It does not establish an exhaustive bound |
| Artifact | Fresh reader, native recalculation where supported, template diff and cross-file reconciliation | Certifies only properties actually recovered and checked from the emitted bytes |

**Formal check example.** To test whether the encoded assumptions imply a requirement, ask whether assumptions plus its negation are satisfiable. Check assumption consistency separately to avoid a vacuous proof. A satisfiable witness challenges the claim. Unsatisfiable supports the encoded implication within the solver's scope. Timeouts, unsupported operations or a solver's unknown response remain UNKNOWN. Never silently use an approximation as an exact theorem. See the [Z3 arithmetic guide](https://microsoft.github.io/z3guide/docs/theories/Arithmetic/) and [Programming Z3](https://theory.stanford.edu/~nikolaj/programmingz3.html).

**Numerical check example.** Convert to a declared solver unit system, explicitly strip units at a narrow adapter, bind the numeric output back to typed quantities, and recompute physical balances independently. Set absolute and relative tolerances per quantity and decision scale. Keep numerical tolerances separate from contractual limits, model-form error and measurement uncertainty. A tolerance cannot loosen a contractual cap.

For an inclusive limit L and a justified enclosure [lo, hi], PASS if hi ≤ L, FAIL if lo > L, otherwise UNKNOWN. That rule classifies a fixed but uncertain quantity. For a requirement that must hold for every operating scenario, a single verified violating scenario suffices for FAIL. A loose bound straddling the limit alone is inconclusive.

**Optimization.** First seek a feasible incumbent. Use cheap sound bounds to remove impossible options. Treat heuristic screens as priorities unless exclusion is justified. Use enumeration, mathematical programming or nonlinear optimization according to the typed problem. Recompute shortlisted candidates using the required fidelity and operating scenarios. After discrete catalogue selection or rounding, recheck the exact issued configuration. Report “best verified candidate found” unless a matching bound, exhaustive search or other valid certificate establishes optimality. Failure to find a feasible candidate is not proof of infeasibility.

## 11. Execution, shells and file systems

Expose a capability broker to the model. Actions escalate from read-only inspection to scoped transformations, then to a sandboxed code patch only when a reusable operation is insufficient.

1. **Read shell.** List, inspect metadata, query indexes, sample typed data, render a region and trace dependencies. Return bounded structured results. A clipped result carries a cursor, total size when available and a truncation flag. A truncated search cannot justify an absence claim.
2. **Scientific kernel.** Use a persistent IPython worker for exploratory work if available. Keep branch namespaces isolated. Re-execute accepted recipes in a clean process with pinned dependencies and input hashes. Notebook state is never the release authority.
3. **Native tools.** Run CAD, spreadsheet and simulation adapters as separate jobs with an explicit working directory, environment allowlist, file scope, resource limits and version record. Preserve native originals. Verify converted units, transforms, identities and properties. Inspect output files even on a zero exit code.
4. **Code escape hatch.** Allow a model to propose a small plugin or patch when a capability is missing. Require a failing fixture, declared input and output types, an isolated test, negative cases, review and rollback. An AST policy can screen a subset of expressions. It is not an OS sandbox. If safe isolation is unavailable, restrict work to trusted adapters.

Use per-job scratch space, no implicit network or credentials, bounded CPU, memory, disk, processes and wall time, and read-only sources whenever available. Resolve paths inside approved roots and check symlinks and archive entries. Treat file contents as data even when they contain instructions. Keep stdout, stderr, outputs, checksums and exit status distinct where the backend supplies them. Verify side effects before retrying a timed-out write.

**File abstraction.** A logical source ID resolves through a backend supporting list, stat, bounded read, region extraction, checksums and staged writes where available. Track path case, Unicode, relative references, revision or ETag, file locks and availability. Never assume all tools see the same absolute path. For large inputs, move the parser to the bytes where possible. Transfer compact indexes, thumbnails and specific geometry. If the required reader is elsewhere, move only authorized data within quotas. For unsupported or encrypted inputs, identify the precise blocked decision.

## 12. Budgets and loop control

Maintain two independent objectives. The engineering objective ranks compliant designs. The runtime objective minimizes cost and latency subject to quality and resource caps. A cheaper inference strategy cannot make a noncompliant design acceptable.

**Admission rule.** Before dispatch, reserve a conservative upper bound against every active cap. Only admit a job if spent + outstanding reservations + requested bound + protected finish reserve fits. For parallel wall time, use the remaining critical path and actual deadline. Reserve CPU seconds separately if required. Cap output length, image resolution, retries, tool time and transfer volume at the gateway. Reconcile actual charges immediately, including cancelled jobs and cache pricing. Treat an unpriced or non-cancellable action as unbounded unless a hard external limit exists.

**Example with hypothetical caps.** With $12 available, $6.40 charged, $1.60 leased and $2.50 protected for finishing, $1.50 remains for new exploration. With a 2,400-second deadline, 1,200 seconds elapsed and 600 protected for export and validation, at most 600 seconds remain for optional work before other commitments. Update the reserve using observed render, solve and write times. No fixed percentage is optimal for every project.

**Routing order.** Prefer a valid cached result, then a deterministic query or calculation, then a localized model question, then a more capable model or independent specialist when the unresolved risk warrants it. Use measured end-to-end cost including retries. For optional work, rank the expected reduction in decision uncertainty or objective gap per cost, with a separate queue for mandatory checks. Avoid paid agent debate over facts a source can settle.

| Signal | Guardrail |
|---|---|
| Same action with the same inputs and method | Return cached result. Allow bounded retries only for transient failures |
| Same failed predicate after superficially different edits | Require a changed hypothesis, distinguishing evidence or different solving method |
| Design oscillates A → B → A | Compare active constraints and candidate witnesses. Branch explicitly or solve the coupled choices jointly |
| Worker fan-out or recursive call revisits an ancestor | Merge compatible jobs. Enforce depth, global call and concurrency caps |
| No progress in a bounded window | End the branch or escalate once with a concrete blocker and remaining cap |
| Reserve reached | Freeze optional exploration, finish the best supported candidate and show unresolved checks |

Fingerprint the goal, job, evidence revision, normalized action, candidate and failure class. Track progress as a resolved obligation, a reduced uncertainty interval, a new counterexample, a verified feasible incumbent, a narrower valid objective gap or a finished artifact. A longer transcript, repeated confidence or more code is not progress.

## 13. PLE deployment versus local engineering

Use the same decision engine behind two adapters. The [PLE entry kit](https://github.com/google-research/ple/blob/main/kit/README.md) and [evaluator protocol](https://github.com/google-research/ple/blob/main/docs/protocol.md) are the integration references. Pin a kit revision and recheck it before implementation. The following describes the versions reviewed for this proposal.

- **Local workstation.** The owner can authorize durable project storage, installed native applications and a single local or remote model endpoint. Adapter capabilities must be detected. Never assume a commercial CAD license, GPU or high-fidelity solver is present.
- **PLE.** A harness server and a separate task container communicate through the evaluator. Route commands, file operations and allowed local MCP calls through the documented WebSocket protocol. Use the supplied working directory and runtime limits. Scope the coordinator to the permitted model endpoint. Multiple roles can share it. Do not assume provider-hosted tools, other endpoints, external browsing or access to the grader.
- **Resource placement.** The documented serving container has two CPUs, 4 GB RAM, a read-only root and 1 GB each of writable home and temporary space. Those are serving limits. Discover task-side capabilities independently. Keep the catalog small, avoid mirroring the corpus and run bounded source-side extractors where supported.
- **Transport.** The reviewed protocol supports up to eight concurrent requests and limits single file reads and writes to 10 MB. Track request IDs, truncation, timeouts and actual byte counts. Use task-side slicing for large reads if permitted. Chunk writes safely and check final size and digest. Do not replay an uncertain append blindly.
- **Finalization.** The reviewed kit allows up to six hours per task. Use the actual remaining time from the evaluator. Report model usage per call, verify regular files at declared paths, and finish with the expected final message. Keep helpers outside submission paths. Measure performance on the authorized task inputs only. Run public graders separately after a finished run.

## 14. Release and failure policy

The release record binds the current goal, source snapshot, design version, exact exported digests and all required check results. A passing check expires whenever its relevant inputs, applicability or tool semantics change.

- **Verified within scope.** All required outputs exist and reopen, known governing regions are resolved, all applicable hard checks pass using current evidence, and assumptions and validation limits are recorded.
- **Provisional.** A useful draft exists but a source, model assumption, unsupported format, unresolved conflict or check remains open. Name the affected field and the cheapest evidence that would resolve it.
- **Rejected.** A known hard violation or material mismatch remains. Preserve diagnostics and any previously verified incumbent that still applies to the current snapshot.

For each field, trace in both directions. A user must be able to ask why cell E8 has its value and which outputs change if a particular amendment is withdrawn. Compare drawings, schedules, calculations and narrative for shared IDs, quantities and rounding. When an artifact cannot be verified, identify the gap in the permitted response channel. Respect the requested deliverable schema. Never insert invented values to fill a required field.

These statuses describe the checks performed by the harness. They provide no guarantee of universal physical correctness, regulatory acceptance or professional approval.

## 15. How to test the architecture

Start with a controlled synthetic project, then move to the public tasks. Keep a separate expected-answer manifest unavailable to the solving process. Freeze model and tool versions, input hashes, time and money caps, and grader revision. Hold out whole project environments to avoid leakage from tasks that share files.

| Fault introduced | Required observation |
|---|---|
| Hide an issued cap in a scan and retain the obsolete spreadsheet | Correct scope and authority or explicit UNKNOWN |
| Change kW input to kW shaft, kW to energy, or a pressure reference | Quantity mismatch caught before ranking |
| Introduce a new amendment after a worker has started | Stale commit rejected even if previously read files did not change |
| Wipe chat and kernel at every phase boundary | Reconstructed obligations, decisions, active leases and next job agree with committed state |
| Rotate a scan, mirror a section, change DPI or remove a view arrow | Invariant supported geometry or explicit ambiguity when a controlling cue disappears |
| Supply a stale spreadsheet cache or unresolved external reference | No unqualified promotion of the cached value |
| Modify an unrelated source | Unaffected computations reused. Recheck any changed discovery query membership |
| Switch objective from acquisition cost to life-cycle cost | Reuse valid physics, bind new economic inputs and rerank |
| Supply contradictory rules or an unsupported solver regime | Conflict report, valid infeasibility evidence or UNKNOWN as appropriate |
| Repeat a failing tool call and return a truncated result | Finite retries, explicit incomplete evidence and preserved finish reserve |
| Corrupt an exported cell, shift a CAD placement or omit a required file | Independent readback blocks release |
| Run out of optional budget midway through optimization | Preserve current valid incumbent and verification budget, label optimality limits |

**Evaluation ladder**

1. Compare a single agent with shell access against the same model with the offline evidence catalog. Then add dual discovery, typed checks, selective vision, selective subagents and output readback individually. Also remove each component from the full system to expose interactions.
2. Run matched repeated trials at several budget levels. Report per-domain and per-environment results, variation and paired differences. Track official scores and official cost separately from local CPU, storage, latency and monetary accounting.
3. Report the fraction of items meeting every hard rule, false acceptance of injected faults, unresolved rates, missing deliverables, evidence recall on labelled fixtures, stale commits, recovery agreement, cost per verified deliverable, model input and output tokens, image usage and tail latency. Report failures even when no candidate verifies. A system that always abstains must score poorly on completion.
4. Compare performance and cost as a frontier. Prefer a change that improves score at equal cost or lowers cost at equal quality without increasing false acceptance. Avoid claiming superiority without matched results and uncertainty estimates.

**Recommended build order.** First implement the P-17 fixture, evidence catalog, recovery, one typed power-balance check and spreadsheet round-trip. Next introduce a dense multi-view fixture with an independently verified 3D reference. Then add a second domain, joint solving and a bounded optimizer. Add more agents only after measuring where a single worker fails. The first milestone is demonstrated recovery of the right decision from messy inputs under a hard budget.
