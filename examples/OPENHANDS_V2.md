# Smater V2 local OpenHands route

Run these commands from the Smater-Dev/RPLM directory on the prepared Mac. The
separate campaign lives in Physical-Engineering/.smater/local-v1/openhands-v2.
It reads the existing SDK, source snapshot and readiness receipts and rechecks
cached Docker IDs. It stages a new V2 runtime. It does not edit the IDE setup,
read earlier solver decisions or submit anything for grading.

## Before paying for inference

Run `.venv/bin/python -B -m examples.openhands_v2 check` for offline verification.
Double-click Check-OpenHands.command or use the following command to check the account.

```sh
.venv/bin/python -B -m examples.openhands_v2 connect
```

Use an OpenHands **LLM** key. The prompt hides input. If set, OPENHANDS_LLM_API_KEY
or LLM_API_KEY supplies the key instead. Keep the key off the command line.
The check requests the model catalog and initializes the local SDK. A successful
check confirms listing and routing. Only an actual completion can demonstrate
inference access and available credits. The runner pins openhands/claude-opus-5-5
and ignores LLM_MODEL. No fallback is available.

## When authorized to spend credits

For **Task 5 only**, run the following from the project directory. The command
asks for a hidden key, stops when Task 5 seals and refuses to start a different
task. The 300-decision ceiling includes child jobs and does not cap the cost.

```sh
env -u OPENHANDS_LLM_API_KEY -u LLM_API_KEY caffeinate -i .venv/bin/python -B -m examples.openhands_v2 run --task 5 --calls 300
```

Omitting --task allows the queue to continue automatically.

The run command sends Smater frames, selected task evidence and requested image
crops to the hosted model through OpenHands. Use only with appropriate permission
for those data. Smater controls the Docker task, tools and same-model reasoning
children. The decision budget includes every child and review. For example,
the following invocation allows at most 60 decisions across all remaining tasks.

```sh
.venv/bin/python -B -m examples.openhands_v2 run --calls 60
```

Choose a cap appropriate to the credit balance. This limits decisions, not
money. Each task also has a maximum of 300 model calls, the controller budget
and a hard task deadline. New attempts begin at Task 5. Only sealed attempts
advance the queue, through Task 29. Keep the Mac awake. Repeating run reattaches
to a living worker under its original deadline. A call cap or closing the
terminal does not freeze that deadline. A stopped or expired worker requires
review. Do not delete the private attempt or reboot it blindly.

Each attempt has audit.jsonl, jobs.jsonl, a provider directory with private
decision receipts, controller records and a replay when sealed. Use provider
receipts for reported token counters and costs. Missing cost stays unknown.
An outstanding .reserved marker with no response blocks automatic recharging.
For an uncertain or invalid model response, inspect the private receipt and
provider activity before deciding whether a new attempt is appropriate.

## Reinstall the separate SDK environment if needed

The prepared Mac already has it. On the same directory layout, with uv installed
and a working Smater V2 virtual environment, use the following if it is absent.

```sh
dest=../../Physical-Engineering/.smater/local-v1/openhands-v2
umask 077
mkdir -p "$dest"
uv venv --python .venv/bin/python "$dest/inference"
uv pip install --python "$dest/inference/bin/python" openhands-sdk==1.73.1
```
