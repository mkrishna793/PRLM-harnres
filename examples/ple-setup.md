# Official PLE development tasks

Google hosts [Physical-Engineering’s Last Exam](https://huggingface.co/datasets/google/physical-engineerings-last-exam). Each user must accept the access conditions on Hugging Face. The [dataset access form](https://huggingface.co/api/datasets/google/physical-engineerings-last-exam) includes a commitment against redistribution or public reposting. Keep the download, database contents, container images and generated task outputs private.

## Get the harness

Use Python 3.12, [uv](https://docs.astral.sh/uv/) and the [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli). From the repository root, install the locked dependencies, authenticate with a read token belonging to the authorized account and stage the engineering runtime in a new directory.

```sh
uv sync --locked --python 3.12
hf auth login
.venv/bin/python -m smater_ops stage .smater/engineering
```

The staged runtime uses EngineeringSession. The original server remains available for historical comparisons. No inference is required for setup.

## Use a case-sensitive filesystem

The official snapshot contains eight pairs of files whose names differ only by case. On Linux, the default project volume generally works. On a case-insensitive Mac, use an existing case-sensitive volume or create a new one for this project. Run the creation command only once.

```sh
mkdir -p .smater/ple-storage
hdiutil create -size 6g -type SPARSE -fs 'Case-sensitive APFS' -volname SmaterPLE .smater/private-ple.sparseimage
hdiutil attach -nobrowse -mountpoint "$PWD/.smater/ple-storage" .smater/private-ple.sparseimage
```

After rebooting, repeat the attach command before accessing the snapshot.

## Fetch and verify the private snapshot

```sh
.venv/bin/python -m examples.ple_setup fetch
.venv/bin/python -m examples.ple_setup verify
export TASKS_DIR="$PWD/.smater/ple-storage/original/tasks"
```

Both commands accept `--directory /absolute/private/path/original`. The directory contains the `tasks` folder. Fetch requires a new destination. Verification runs locally without a token. Keep the source immutable and put caches, runs and work copies outside the verified tree.

The downloader selects revision `cff3e546812e6528c2671ee3a513136254361d78` of the official development set and retrieves all files under `tasks/`. It checks a single SHA-256 digest of sorted relative paths and file hashes. The original snapshot has **29 tasks, 33,410 files, 49 Dockerfiles and 45 SQL files**. Local edits, extra files, missing files and Git LFS pointer stubs will fail verification.

## Docker and evaluation infrastructure

For the evaluator, install Docker and use the [official PLE SDK](https://github.com/google-research/ple). The following commands check out the SDK revision used for this project. They do not run any tasks.

```sh
git clone https://github.com/google-research/ple.git .smater/ple-official
git -C .smater/ple-official checkout --detach 5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2
uv sync --project .smater/ple-official --frozen
docker version
```

The original task directories carry their environment specifications, build contexts, database setup and verifiers. Use the SDK and Harbor to build and isolate those environments. Keep SQL inside its corresponding task environment. A complete task download does not prebuild images, provision model access or guarantee that every service starts on every host.

For local testing of the harness see [runtime verification](../reports/engineering-runtime/README.md). For the earlier paired evaluation workflow see [the comparison guide](phase16.md).
