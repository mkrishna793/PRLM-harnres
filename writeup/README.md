# Development evidence and deployment

This is a research release. The [writeup](kaggle.md) is a draft. The SHA marker is resolved in an external copy so the document can identify the exact commit it describes. Recreate it with `python3 writeup/render.py > ../kaggle-draft.md` from a clean checkout. Review the submission status before publishing.

### How to read the figures

* [Architecture](architecture.png) shows the intended engineering path. Investigation, plan review, source challenge and delivery review are scoped tasks of the same model.
* [Score and decisions](score-vs-decisions.png) plots every graded, sealed attempt in [the ledger](observations.csv). Decision counts are from the hash-checked usage files. A count measures model interactions inside a particular attempt. There is no conversion to dollars or provider tokens.
* [Coverage](coverage.png) uses [one row per task](coverage.csv). An open state means a missing seal in these campaigns. Earlier attempts under other configurations may exist. The chart reports the later Sol scoring method for overlapping tasks. The Antigravity diagnostic sits outside the scored sample.
* Regenerate the PNGs with `python3 writeup/figures.py` in an environment with Matplotlib. The [cover](cover.png) uses synthetic counts to illustrate cancellation. These assets are independent of the model runtime.

The private run records identify GPT-6.2 Sol and GPT-6.3 Astra at high effort. These are recorded campaign labels, without independent provider attestations. The archived Antigravity channel does not establish a provider model. Programmatic scores are local task grader results. Estimated scores are local Codex rubric judgments. The two review-correction estimates combine checks with judgments. Scores are points out of 100. A blank field is unmeasured. Nothing here establishes a 29-task score.

The two study counts in the CSV are Studio program events and current RLB bindings from saved workspaces. A binding need not represent a correct calculation or direct observation. The V4 execution audit used different instrumentation. Its corresponding count columns are deliberately blank.

The Task 16 diagnostic ZIP has 9,912 bytes and SHA-256 `1fe52d6d2c9d4a36d7cd65b62fa8f03dbf422a15887b91427af4d36b6dbdb61e`. Three saved copies matched, including the one read by the local checker. The worker stopped at the review budget. The final response was empty. Neither this ZIP nor the historical replay scorer is included in the runtime. The CSV contains hashes of the source score and usage records to support later comparison. No private session logs, task inputs, answer archives or credentials are published.

### Running the entry

`serve.py` creates a task-specific workspace and invokes `harness.run`. The PLE transport declares a single model. The competition adapter rejects inconsistent credentials and model names. In the default Neon configuration it uses native Gemini `thinkingConfig.thinkingLevel=XHIGH`. The optional chat transport sends `reasoning_effort=xhigh`. There is no thinking budget parameter. Each model call receives a new state packet, without replay of prior private model blocks. Transport retries are bounded and can incur cost. A malformed or incomplete response cannot directly invoke a tool. Source-free exact text copies have a small RLB readback check. Engineering tasks use the reviewed session.

The SDK exposes `verify.reconcile_rows(expected, observed, keys=['area','tag'], value='quantity', unit='unit')`. Both tables must use nonempty string identifiers, explicit common units and finite numbers. Choose a key that is unique at the decision level. Normalize units explicitly, and construct the expected rows from independent sources. Reusing the same calculation on both sides can hide an interpretation error. In Studio, `action=research` lists direct observation coverage. Manually typed and upstream values can be legitimate, so absence of direct extraction is a review signal.

### What remains before entering Kaggle

The kit version used during development is [google-research/ple at 40357c9](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3). Follow the current [competition requirements](https://www.kaggle.com/competitions/physical-engineerings-last-exam/overview/submission-requirements) and [export rules](https://github.com/google-research/ple/blob/main/docs/artifacts.md).

From the official kit checkout, set `ENTRY` to this checkout. The first two commands require no provider inference.

```sh
uv run python -m kit validate "$ENTRY"
uv run python -m kit build "$ENTRY"
```

For an existing, genuine autonomous dev run, recover its original output with the documented importer. Avoid importing a replay, a manually assembled folder or a private review capture. Preserve the original evidence and record model and judge details.

```sh
uv run python -m kit artifacts "$ENTRY" --from "$ORIGINAL_RUN"
uv run python -m kit artifacts "$ENTRY"
```

If no qualifying export exists, the organizer's route is `uv run python eval/run.py "$ENTRY"`. This may consume model credits. The selected dev model can differ from the submission model. The organizer treats missing tasks as zero. Use a genuine model endpoint for the live check and keep credentials outside the repository.

```sh
uv run python -m kit check "$ENTRY" --env-file "$PRIVATE_PROXY_ENV"
```

Update the evidence and the figures for the actual submitted runs. Commit the unpacked artifacts, code, license and configuration together, run both kit checks against that revision, and use the exact full SHA in the submitted Kaggle Writeup. A draft does not enter the competition.
