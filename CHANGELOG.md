## 5.2.0 · Competition integration

* Run the PLE engineering session with the selected proxy model and RLB 3.2 research checks. Keep the Antigravity and OpenHands campaign transports separate.
* Inspect indexed sources before writing a plan. Link extracted fields to typed studies, then see which studies have direct observations in the research summary.
* Compare independently derived and delivered schedule rows by composite key with `verify.reconcile_rows`. Missing keys, duplicates, unit mismatches and non-finite values fail the check.
* Distinguish archived interactive evidence from competition artifacts. See [the development report](writeup/kaggle.md).

# Smater RPLM changelog

## 5.0.0

The [RLB 3.0 SDK](SMATER-V5.md) introduces a shared engineering graph for source evidence, decisions, scenarios and deliverables. The previous workflows remain available.

- Compare alternate interpretations in separate branches, scope assumptions to individual calculations and preserve rejected alternatives in the register.
- Search a declared design space, screen infeasible choices, reuse calculations and restore interrupted searches from a checkpoint.
- Check computed values against supplied references and reopen generated deliverables to verify the package.
- Run the [synthetic pump and motor study](examples/v5_decisions.py) offline. Its results cover that fixture only. For real projects, review source coverage, modeling assumptions and the independence of reference values.

## 2.1.0

This release brings the engineering controller, Python SDK and document workflow into the same checkout. The package, isolated SDK and MCP status report 2.1.0. Engineering features report 2.1 and document features report 2.2. These subsystem identifiers are independent of the V2 decision protocol.

### Engineering work

- Discover files, templates and drawing annotations with the data-room inventory. Record numeric limits, governing rules and excluded alternatives before choosing an optimum.
- Group independent reads, bind inputs to earlier results and inspect a calculation graph before running it. Reuse unaffected calculations when inputs change.
- Keep source-backed decisions and risks across turns. Give child investigations a scoped question and use their returned evidence in the parent.
- Build reports, schedules and registers with [document tools](DOCUMENTS-22.md). Validate schemas, cross-file relationships, source citations and final artifact paths.
- Reopen outputs for review, challenge the controlling assumptions and return specific discrepancies for repair. [Review limits and reading progress](ENGINEERING-21.md#review-budget-and-measurement) describe what can be reused.

### Integration and operations

- The [MCP adapter](examples/phase19.md) retains five tools. Decision frames expose capability information and prioritize recent observations under a bounded reply size.
- The [experimental OpenHands adapter](examples/OPENHANDS_V2.md) uses an independent inference environment and private receipts. Model availability and service access depend on the operator's account.
- Added a [cross-domain pump example](examples/pump_duty.py) and checks for version agreement across the lockfile, SDK, isolated worker and stdio MCP. The CAD crash test now runs on the base installation too.

### Upgrade

Use a separate checkout and run `uv sync --locked --python 3.12`. Re-select any [optional engines](docs/harness.md#optional-engines) you need. Keep existing attempts on their pinned runtime and save audit records before switching. Run the [offline example and tests](README.md#test-the-checkout) before provisioning a new private campaign. No benchmark data or model access is bundled.
