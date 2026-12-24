# Autonomous engineering sessions

The PLE entry in [serve.py](../serve.py) accepts protocol 1 over WebSocket. It creates one temporary workspace per connection and runs [run_ple](../smater_rplm/autonomous.py). The model is chosen by the SDK. The existing manual `ple-serve` and reviewed IPython workflows remain separate.

## Execution

1. Mirror the task's public files into a private input directory and compare SHA-256 digests. Inputs larger than a single RPC use slices. The transfer limit is 4,096 regular files and 1 GiB combined. The project reader also has per-format limits. Check the status of skipped, unsupported and partially read inputs.
2. Build an indexed project and a SQLite dependency graph. The controller schedules a source discovery child on projects with at least eight files if the initial plan omitted delegation. A model can request further reasoning children. The scheduler shares evidence, caps the graph at depth eight and executes ready jobs sequentially. The same model handles all roles.
3. Retrieve compact evidence with `source_map`, `survey`, `candidates`, `search` and `read`. Inspect original spreadsheets and drawings when text is insufficient. The map ranks unbound candidate regions. It cannot detect every engineering rule. A bound span does not close a document review.
4. Bind exact quotes from observed references. Repeated text requires an offset. Convert scalar quantities with Pint. Label distinct operating cases separately. Conflicting alternatives stay open until the model observes competing sources and records its authority for choosing one. After a rescan, graph access marks changed inputs and downstream results stale. Run the affected calculations again.
5. Use `independent` to check the supported physical models or `feasible` to optimize. Use `guide` to retrieve exact parameter schemas. A failed independent check needs a corrected check of that scope. An unsupported model or an unsuccessful nonlinear search cannot establish feasibility. Check units and scenario assumptions before optimizing.
6. Use the task-side `python` tool for other calculations and deliverables. Each cell starts in a fresh process and includes its own tests. A failed cell returns bounded diagnostics. Only the root may declare an artifact manifest. Put the final deliverables in a single tested manifest, up to 32 files and 128 MiB each.
7. A separate same-model reviewer starts with the goal and file manifest and must independently open, read and test every delivered file. A revision changes the manifest and requires another review. The controller compares hashes, checks protected inputs and file formats, then sends the result to PLE. Failed release attempts never trigger the older pilot's manual draft relay.

## Example of a graph-backed calculation

Use separate decisions after observing each new result. These illustrative jobs assume a prior search returned a unique reference to the quoted passage.

```json
{"op":"bind","items":[{"name":"station.demand","ref":"<observed ref>","quote":"2000 mA","unit":"A"}]}
```

```json
{"op":"feasible","save_as":"station.count","spec":{"c":[1],"bounds":[[0,6]],"integrality":[1],"constraints":[{"a":[1],"min":{"$fact":"station.demand","numeric":true}}]}}
```

This example assumes each station provides 1 A. The numeric substitution takes the magnitude in the stored unit. `facts(name="station.count")` returns a linked design result. Only substitutions through the graph create these edges. Values copied manually into arbitrary Python do not acquire automatic source lineage.

## Boundaries and operation

- For local testing see the [engineering runtime guide](../reports/engineering-runtime/README.md). For a paid trial see the [two-model instructions](phase16.md). Keep provider secrets outside all staged entries.
- `MODEL_BASE_URL`, `MODEL_NAME` and `MODEL_API_KEY` come from the evaluator. The controller uses Chat Completions, accepts proxy settings, rejects redirects and requires usage counters. A parameter rejection can trigger one retry using the alternate token-limit parameter. Other uncertain failures stop the run.
- Defaults per task are 100 model calls, 4,000,000 token budget units and a 96,000-byte context envelope. The scheduler reserves conservatively using byte estimates then settles reported tokens. Configure `SMATER_CALLS` and `SMATER_TOKENS` in the entry environment. Provider billing is authoritative. The optional flat tariff uses integer microdollars per token in `SMATER_INPUT_MICROS`, `SMATER_CACHED_MICROS`, `SMATER_OUTPUT_MICROS` and a positive `SMATER_BUDGET_MICROS`. Without tariffs, cost is unknown. Benchmark summary prices are separate estimates. Judge charges need separate accounting.
- PLE owns the isolated task environment. Generated code can exercise task-user permissions. Resource limits and the readback instrument are diagnostics, not a hardened sandbox inside the task. Never route generated code to a workstation shell. Direct task applications can be queried only through the task's advertised MCP servers. The model endpoint and its credentials stay in the harness.
- The server keeps per-connection SQLite state and `run.json` in temporary storage. A compact `SMATER_RUN` event with usage, recursive edge count, artifact digest and tool counts goes into the evaluator log. Server workspaces are removed on disconnect. The paired CLI resumes between completed tasks. A process crash does not automatically replay uncertain billable calls.
- The default container includes the core dependencies. STEP needs optional OCP and OCR needs local English Tesseract data. Specialized external solvers require their own installations. Verify engine availability in the actual runtime. A verifier PASS applies to its specific model and claims. Benchmark acceptance is distinct from the Phase 9 engineering release contract.
