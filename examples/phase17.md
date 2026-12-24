# Phase 17 · Kaggle Benchmarks pilot

This is a **local PLE development runner**. It connects a Smater container to the Kaggle Benchmarks model proxy through a host-only bridge. The official PLE kit runs and grades one task. It does not publish a Kaggle benchmark, create a competition submission or authorize a batch.

## Checks that do not spend inference credits

Run these in the project directory. The first command lists the current quota and model candidates. The second also checks the local provider routes. It creates temporary credentials through the Kaggle CLI in a private directory that is removed immediately.

```sh
.venv/bin/python -m smater_rplm.kaggle17
.venv/bin/python -m smater_rplm.kaggle17 --check-routes
```

Quota values are in microdollars. Divide by 1,000,000 to read USD. The daily and monthly limits both apply. Use a model only if the CLI task catalogue, the local proxy list and the PLE kit agree. Availability, rate limits and credit terms can change.

The planner needs the pinned public task directory. This workspace keeps its private, case-sensitive snapshot on a disk image. When it is unmounted, mount the image read-only before planning.

```sh
hdiutil attach -readonly -nobrowse -mountpoint "$PWD/.smater/ple-complete" "$PWD/.smater/ple-snapshot.sparseimage"
.venv/bin/python -m smater_rplm.kaggle17 --out .smater/phase17-wind
```

The default is `gpt-oss-120b` on `wind-diaphragm-shear`. It was the verified **catalogue overlap** at build time. The default model route accepts text only. Image messages are refused locally. For tasks requiring vision, choose an explicitly available visual route and plan a separate directory. Do not assume that every model visible in Kaggle's online catalogue is served locally.

Use `--sdk` and `--tasks-dir` to supply different local paths. The plan stages a clean entry, compares the selected folder against the SDK's exact published digest and checks the official SDK's staging rules. All judge-assisted tasks and mismatched task revisions are rejected. A dry plan never starts Docker, authenticates a model, or sends project content.

## Live execution is separately authorized

This section describes a future credit-consuming action. The runner requires Docker, Harbor, a current Kaggle CLI login, an approved budget and verified upper prices for the selected model. It sends engineering context to the Kaggle model proxy. Confirm that the dataset access terms and provider terms allow that use. No live inference was part of the build.

The example below requires all three environment variables to be supplied deliberately. The prices are **USD per million tokens**, including any provider-specific surcharges. For input use a conservative rate that covers cached tokens too. With no trustworthy rates, stay in planning mode.

```sh
.venv/bin/python -m smater_rplm.kaggle17 \
  --out .smater/phase17-wind --model gpt-oss-120b --task wind-diaphragm-shear \
  --input-rate "${INPUT_UPPER_RATE:?set verified price}" \
  --output-rate "${OUTPUT_UPPER_RATE:?set verified price}" \
  --trial-usd "${TRIAL_CREDIT_CAP:?set approved cap}" \
  --allow-kaggle-trial
```

The host restricts egress from the adapter to an HTTPS Kaggle endpoint from the CLI. The SDK sees a temporary local password. The entry contains no account modules, CLI credential file or local expense ledger. The launch environment excludes personal provider keys and external judge settings. A provider failure cannot trigger another model or a personal billing fallback.

## Credit controls and recovery

| Default | Meaning |
|---|---|
| No trial authorization | Requires explicit opt-in, trial cap and two tariff bounds |
| 24 calls | Maximum per trial, adjustable up to 100 |
| 4,096 tokens | Maximum generated tokens per call, adjustable up to 12,288 |
| $2 / $10 | Rolling local 24-hour / 31-day caps |
| $0.25 | Minimum available reserve on each remote balance |

The volume estimate uses encoded input size plus framing overhead and the requested output ceiling. The bridge reserves funds before each call, checks the two Kaggle balances before and after, and debits the larger of the reported token estimate and observed quota drop. A one-cent allowance covers rounding. A larger unexplained drop, missing usage, expired credential, timeout or exhausted budget stops further inference. These are **local estimates**. A quota change may lag, unrelated use may reduce the balance, and an in-flight call may cost more than predicted. The runner cannot impose a server-side billing cap or guarantee a completed solve for a specific amount.

The shared ledger is `~/.local/state/smater-rplm/kaggle17.sqlite3`. Keep it private and use the same OS account for related runs. Do not delete it to reset limits. Each trial directory allows one launch. After a pause, inspect `attempt.json`, `sdk.log` and the remote quota. An interrupted or unknown charge blocks subsequent inference until the amount is confirmed and reconciled by an operator through `Meter.reconcile`. Do not use a zero amount without provider confirmation. A later attempt needs new authorization and a new directory. Interrupted SDK trials are not resumed mid-conversation.

A completed trial records its measured PLE result, solver token counts, per-call estimates, quota observations and conservative debit in `attempt.json`. Missing cost information stays unknown. The separate [Phase 16 paired benchmark](phase16.md) does not automatically inherit these credit controls. Do not use it as a Kaggle-funded batch launcher.

[Official Kaggle CLI](https://github.com/Kaggle/kaggle-cli/blob/main/docs/benchmarks.md) · [Kaggle Harbor starter](https://github.com/Kaggle/kaggle-benchmark-harbor-starter-template) · [Official PLE model configuration](https://github.com/google-research/ple/blob/main/docs/models.md)
