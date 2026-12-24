# Phase 9 · Evidence and independent verification

From the repository root, run the [reviewed electrical demo](reviewed/run.py) with `.venv/bin/python examples/reviewed/run.py`. It exercises the real scheduler and IPython workers with deterministic decisions in a temporary project. The expected result is 5 A, 120 W and one independent check. See the [installation and handoff guide](verified-runs.md) for the CLI and native dependencies.

## What a checked result means

For supported built-in models the coordinator checks the arithmetic, matches independent input quantities against current project evidence, checks for open review items and delegates a fresh extraction. It compares the two specifications and independently recomputes the physics. A claim that cannot be established blocks completion. The audit records cover structured quantities. They cannot establish that prose, a drawing interpretation or the chosen physical assumptions are correct.

Use repeated `--require` flags on `smater ask` for each mandatory domain. General questions can still return `PROPOSED`. An exploratory solver result, a formula, or a generated report alone does not fulfill a domain requirement. Operator-authored custom rule sets run through the pinned validator and unit-aware rules. They have no automatically generated physical model or independent recomputation. Inspect the proof's domain list to see exactly which built-in models were independently checked.

| Built-in model | Inputs that must match evidence |
| --- | --- |
| Electrical `dc_parallel` | voltage, resistance_a, resistance_b, current_limit |
| Mechanical `steady_pump` | density, head, gravity, flow, efficiency, shaft_limit |
| Civil `detention` | inflow, outflow, duration, initial_storage, storage_limit, discharge_limit |
| Structural `simple_beam` | span, load_position, load, moment_limit |

### 1. Source binding

Start with a `search` or a `read` of current project records. Collect all independent input refs. Use `schema(domain)` for syntax. Its examples are synthetic. A typical text record is `current_limit = 4 A`. Entering 6 A with that citation fails before independent review. Compatible units are converted for comparison.

Use `assure(spec,refs)`, optionally with `bindings` such as `{"current_limit":{"ref":"…","offset":16}}`. Offsets are zero-based character positions for the numeric literal within the indexed region. Obtain offsets from `read`, since snippets can start partway through a region. A binding cannot override the field identity or quantity.

The binder recognizes labelled text, supported JSON keys, CSV and spreadsheet layouts. It can attach adjacent spreadsheet labels and units. It does not treat arbitrary pictures, ambiguous fields, hidden cells or unevaluated formulas as verified numerical inputs. Explicit assumptions still require engineering judgment.

### 2. Review the project

- Use `survey(offset,limit)` for up to 20 indexed paths at a time. Each row carries a path, first ref and short excerpt. Follow `next_offset`. Submit the IDs of inspected pages through `review_status(surveys=[...])`. Acknowledging a survey counts initial file inspection only. A hidden constraint still needs its own observation.
- Use `review_status(offset,limit)` to find unresolved issues and `coverage` for extraction diagnostics. Observe each flagged constraint. Use `crop` or `focus` for visual pages and `view` or CAD inspection for geometry. Acknowledge a specific flagged issue with `review_item(item_id,refs,reason)`. The refs must be observed. Review decisions are recorded against the inventory digest.
- For conflicting revisions, observe both and provide `selected` with the authoritative ref and explain the decision. Use only the chosen revision for the bound calculation and final claim. Recognizable numeric assignments are compared conservatively. Unrecognized conflicts can still be missed. Unsupported content, unresolved values or ambiguities without adequate evidence remain open.
- Run the review before attempting a final answer. Correct the inputs in a new revision if the current run is blocked. Do not delete hard cases or drop mandatory domains to get a passing result.

### 3. Formula checks

For `code`, provide varied independent examples for a numeric `def solve(...)` formula. A single generic example is insufficient for reuse. Generated tests vary the inputs and probe boundaries. Generic tests cannot prove mathematical correctness, and strict sensitivity checks may reject valid constant or piecewise formulas.

When applicable, specify an independent reference model. The model is recorded with the recipe and reapplied for new rows. Supported names are `efficiency(w,eta)`, `branch_current(v,r)`, `ohms_law(i,r)` and `kinetic_energy(m,v)`.

```json
{"action":"plan","jobs":[{"op":"code","model":"branch_current","source":"def solve(v,r): return v/r","cases":[{"inputs":{"v":12,"r":6},"expected":2}]}]}
```

### 4. Independent same-model verification

A root finish that includes a built-in check schedules one or more `audit` jobs. Nested reasoning tasks propagate their evidence to the root. The verifier starts with the original question, assigned domain and an opaque request ID. Its packet excludes the producer's answer, pin history and calculated values. In manual mode send only the audit packet to a separate same-model context. The harness can enforce separate packets and source observations. The operator controls the human or model receiving them.

The verifier must obtain its own observations via read-only evidence tools, derive the values, then reply with `{"action":"finish","spec":{...},"refs":[...]}` using the full specification. A separate numerical implementation checks both results, including capacity constraints. On returning to the parent frame, confirm the audit result and repeat the parent finish with the approved release digest when applicable.

Replay a completed job offline with

```sh
.venv/bin/smater proof PROJECT --workspace WORK --job JOB_ID
```

Supply `--contract FILE` for reviewed releases. The result includes the inventory digest, coverage totals, review decisions, field-level source locations and the independent comparison. Changed project revisions or corrupted verification data prevent release. A replay checks the stored evidence and recomputes the comparison without another model call.

### 5. Context under pressure

The coordinator reserves space for instructions, media, the reply, pinned evidence and recall handles. It prioritizes requested pages and unresolved failures or conflicting evidence. Optional detail starts at 6,000 UTF-8 bytes, increases by 2,000 per active risk row up to 18,000 and always respects the remaining capacity. Old tool results and earlier images can be retrieved by job ID. If mandatory content cannot fit, the coordinator blocks. The byte budget estimates working context and does not measure billed model tokens.
