# Paired PLE evaluation

Two models, one frozen harness and one task revision. The local comparison runs through the [official PLE SDK](https://github.com/google-research/ple) on a Docker host. The [competition guide](https://ple-bench.com/competition/guide) describes separate Kaggle entries, each declaring a single sponsored model. A local score does not establish a leaderboard result. Confirm the provider and quota that apply to each selected ID. Kaggle credits do not by themselves configure a local provider or judge.

## Plan offline

Use this repository's Python environment, with the PLE checkout at `.smater/ple-official` or pass `--sdk /path/to/ple`. Install the official SDK's dependencies separately. The runner uses the SDK's virtual environment or `--sdk-python` for SDK commands.

Set `MODEL_A` and `MODEL_B` to different provider/model IDs. The default ID in the source submission is an example for SDK validation. The following command substitutes your choices in two separate copies and spends no model credits.

```sh
.venv/bin/python -m smater_rplm.competition \
  --models "$MODEL_A" "$MODEL_B" --out .smater/paired \
  --tasks-dir "$TASKS_DIR"
```

The default plan covers the 29 public dev IDs from the installed SDK, 58 trials. To plan a smaller pilot, use a **separate output** and add `--tasks wind-diaphragm-shear seismic-diaphragm-shear`. The planner validates both submission specifications and freezes hashes of the selected runtime sources, lockfile, SDK and task roster in `plan.json`. It only copies runtime Python sources, project metadata, lockfile and the entry configuration. It does not copy this workspace's dataset, earlier runs, credentials or git history.

The planner tests source staging using the SDK. When the output sits under a Git-ignored folder, it initializes empty Git metadata in each model directory so the SDK sees the entry source. It creates no commits or remotes. Keep the whole output private.

For a container build without model calls, from the SDK directory run `python -m kit build /absolute/path/to/model-1/entry --work /absolute/path/to/private/build` with the SDK Python. This requires Docker and dependency downloads. The SDK's `kit check` command can call the configured model even with `--no-smoke` because the connectivity probe runs separately. Use it only with an authorized endpoint and budget.

The task MCP adapter uses the evaluator's HTTP protocol for declared servers. It negotiates the MCP version, obtains the tool catalog and exposes JSON or event-stream responses to the controller. Long results have a bounded per-task cache. Use the result ID and continuation offset instead of repeating calls with side effects.

## Authorized runs only

Supply the same read-only `--tasks-dir` for planning and every resume. The planner records each selected task's SHA-256 tree digest in `plan.json` using the SDK algorithm and reports differences from `eval/dev_set.yaml` in `summary.json` under `changed_tasks`. Without local inputs the plan pins the SDK export hashes. A different snapshot then requires a fresh output directory.

Paid trials refuse any differences from the SDK export by default. To deliberately compare against a newer local revision, inspect the dry-run summary and include `--freeze-local-revision` alongside `--tasks-dir` on each paid invocation. This flag never overrides a previously frozen digest. The runner rechecks the selected task before each launch. Report results against that specific local revision and keep them separate from the exported revision.

Keep the evaluator environment file private and outside every entry and output folder. Configure a compatible model endpoint for each local provider, or the SDK's sponsored model proxy via `MODEL_PROXY_URL` and `MODEL_PROXY_KEY`. Configure the same independent rubric judge using the SDK's `JUDGE_*` variables. For the public competition, use only sponsored IDs. The harness receives the model URL and key at runtime.

The following example **can spend credits**. It authorizes up to two new evaluator trials, typically the first task for both models. Set spending limits with the provider first. Each trial may include many model calls and separate judge calls. The SDK can retry grading.

```sh
.venv/bin/python -m smater_rplm.competition \
  --models "$MODEL_A" "$MODEL_B" --out .smater/paired \
  --tasks-dir "$TASKS_DIR" --env-file "$PRIVATE_ENV" \
  --allow-paid-trials 2
```

Reissue the same command with a new trial limit to continue. The runner starts one task at a time, alternating models. It uses one SDK harness attempt per task. It skips completed measurements, checks the task hashes before running and refuses changed inputs or source versions. If charges or completion are uncertain it stops instead of retrying. Inspect the task log, result and provider history first. Recover missing grades via the SDK's regrade instructions. If the original trial really must be repeated, explicitly plan the affected task in a new output. Do not delete start markers to force a retry.

## Reading the results

* `comparison.csv` includes each measured reward, model ID, judge ID, agent execution seconds and available SDK input, cached and output token counts. A blank field means unavailable.
* `summary.json` computes both means and B minus A only over tasks measured for both models. Check `paired` and `complete` before interpreting the comparison.
* Each model has a separate `entry/` and per-task logs, SDK result files and artifact directories. Verify the complete artifact set with `python -m kit artifacts /path/to/entry` from the SDK before considering publication. The runner does not publish anything.

Optionally pass `--prices /private/path/rates.json` to a plan or resumed run. Supply a JSON object keyed by both exact model IDs. Each value is an object with numeric `input`, `cached` and `output` rates in USD per million tokens. Input includes cached reads. Flat-rate estimates subtract those reads before applying the uncached price. The SDK can omit zero counters. If cache data is unavailable and the two prompt prices differ, the estimate stays blank. This estimate excludes external judge usage, provider-specific charges and tiered pricing. Provider billing remains authoritative.
