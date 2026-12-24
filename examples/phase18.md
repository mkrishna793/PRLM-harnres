# Phase 18 — Private Kaggle Benchmarks integration

The [Kaggle CLI](https://github.com/Kaggle/kaggle-cli/blob/main/docs/benchmarks.md) runs Python tasks in a Kaggle-managed environment. The [PLE kit](https://github.com/google-research/ple/blob/main/docs/rules.md) needs an isolated task world and a separate verifier. A hosted Python task can call Neon without exposing an API key to the Smater solver. The private runtime test found no Docker executable or Harbor package in the assigned image. The local Kaggle proxy also rejected the Neon model with HTTP 404. Neither path currently connects the whole system.

## Reproduce staging locally

The local case-sensitive volume holds the verified [PLE development export](https://huggingface.co/datasets/google/physical-engineerings-last-exam) at SDK revision `b3857a3fea39a695e18f845d4a88f29442e96e75`. Use the existing project checkout and its virtual environments. If the volume is detached, mount it first.

```sh
hdiutil attach -readonly -nobrowse -mountpoint "$PWD/.smater/kbench18/volume" .smater/kbench18/ple18.sparseimage
```

Run the following from the project root. The two CLI download folders are optional. Staging does not contact any model.

```sh
.venv/bin/python -m smater_rplm.kaggle18 \
  --tasks-dir .smater/kbench18/volume/sdk-snapshot/tasks \
  --out .smater/kbench18/verified \
  --runtime .smater/kbench18/results \
  --core .smater/kbench18/core-results
```

This checks task IDs, domains, grading modes and file hashes against the kit, validates a clean single-model Smater entry with the official SDK, and generates the following private outputs.

- `plan.json` binds entry source, SDK files, task hashes and model.
- `model-1/entry/` contains the Smater submission. It excludes the Kaggle host, proxy credentials and verifier files.
- `hosted/` contains 29 Python task definitions. They contain task IDs and digests. They carry no project files, answers or judge rubrics.
- `phase18.json` separates diagnostics from task scores. Unrun or blocked tasks have null scores and usage.
- `smater_neon_core.py` bundles the standard-library runtime, scheduler, context, memory and budget modules with the synthetic test. The original private v2 payload is archived separately at `.smater/kbench18/core.py`.

Detach the volume after use with `hdiutil detach "$PWD/.smater/kbench18/volume"`. Keep input files private. Do not publish the generated jobs or copy gated task folders into a public dataset.

## Execution contract

Each job needs a provisioned host with a complete Smater checkout importable as a package, the official SDK at `/opt/ple/sdk`, the matching private task mount at `/opt/ple/tasks`, Git, Docker and Harbor. The SDK must be able to create the task and verifier containers. The ordinary Kaggle Benchmarks runtime tested here cannot satisfy this contract. No generated PLE job was uploaded. A user-owned credential or an external relay is never a fallback.

With those prerequisites, the task binds to Kaggle's assigned Neon actor. The controller calls the official SDK with one task, one trial and one attempt. It uses two separately authenticated endpoints for solver and judge and fresh conversations. Checks-only tasks omit the judge. On Linux the verifier requires the private Docker bridge gateway. Requests fail closed on unsupported payloads or an uncertain model call. The transport accepts text and inline PNG/JPEG data. The two-call hosted replay tested text only. The full Docker path, multimodal path and rubric grading remain unverified on Kaggle.

The per-job call limit is shared between solver and judge. It is not a monetary cap. The CLI balance is rounded and a full-run cost cannot be inferred from a synthetic problem. Check quota before any future credit-consuming trial. The in-container byte counts are scheduling estimates. The downloaded Kaggle conversation totals are the accounting source.

For each successful job, download only its new Neon run to a fresh directory. Verify the account, task slug and run ID with the CLI. `kaggle18.collect` joins the trusted trial record and redacted verifier files with that receipt. `kaggle_results.report` reports a 29-task mean only after all 29 grades are verified. A self-judge using Neon is a development configuration and can differ from leaderboard grading. [PLE model configuration](https://github.com/google-research/ple/blob/main/docs/models.md) describes the official model routes.
