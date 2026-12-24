"""Stage a pinned Smater PLE entry and run one isolated Kaggle-hosted trial per job."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import yaml

from .competition import ROOT, read_row
from .entry16 import prepare, validate_entry, check_inputs, sdk_python, tree_hash
from .kaggle17 import environment
from .kaggle_hosted import HostedNeon, smoke_source
from .kaggle_plan import plan
from .kaggle_receipt import receipt
from .kaggle_results import NEON, report, verifier_record
from .kaggle_roles import hosted_routes, parts

SLUG = "smater-neon-runtime-18"
MODEL = "google-cloud/gemini-4-neon"


def verify_rows(rows, spec):
    expected = {r["id"]: r for r in spec["tasks"]}
    if len(expected) != len(spec["tasks"]) or set(expected) != {r["task_id"] for r in rows}:
        raise ValueError("unexpected SDK task selection")
    for row in rows:
        official = expected[row["task_id"]]
        if (row["task_sha256"] != official["sha256"] or row["domain"] != official["domain"]
                or row["grading"] != official["grading"]):
            raise ValueError("SDK task mismatch: " + row["task_id"])
    return {k:v["sha256"] for k,v in expected.items()}


def preflight(runtime, core_passed):
    issues = []
    if runtime.get("docker") is not True:
        issues.append("Kaggle runtime lacks Docker")
    if runtime.get("packages", {}).get("harbor") is not True:
        issues.append("Kaggle runtime lacks Harbor")
    if core_passed is not True:
        issues.append("Missing successful Smater Neon scheduler test")
    return issues


def stage(args):
    args.sdk = args.sdk.resolve()
    args.tasks_dir = args.tasks_dir.resolve()
    args.out = args.out.resolve()
    args.sdk_python = args.env_file = None
    args.models = [MODEL]
    rows = plan(args.tasks_dir)
    spec = yaml.safe_load((args.sdk/"eval/dev_set.yaml").read_text())
    hashes = verify_rows(rows, spec)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    entry, = prepare(ROOT, args, list(hashes), hashes)
    validate_entry(args, entry)
    if list(entry.rglob("kaggle*.py")) or list(entry.rglob("*.env")):
        raise ValueError("unexpected private host source in the submission")
    return entry, rows


def hosted_trial(kbench, llm, args, task_id, *, max_calls, expected_hash=None):
    """Entry for one private hosted job with a provisioned SDK, Docker and private task mount.

    Returns an unconfirmed SDK result. Only the collector can join it to a Kaggle receipt.
    No cross-host tunnel. Never call this in the ordinary Kaggle Python image.
    """
    if not shutil.which("docker"):
        raise RuntimeError("Kaggle runtime lacks Docker")
    if not 1 <= max_calls <= 120:
        raise ValueError("invalid total solver plus judge call cap")
    actor = HostedNeon(kbench, llm, max_calls=max_calls, max_output=32000, max_bytes=8_000_000)
    entry, rows = stage(args)
    task = next((r for r in rows if r["task_id"] == task_id), None)
    if task is None or not task["inputs_present"] or (
            expected_hash is not None and task["task_sha256"] != expected_hash):
        raise ValueError("missing task or inputs")
    check_inputs(args)
    if tree_hash(args.tasks_dir/task_id) != task["task_sha256"]:
        raise ValueError("task changed during staging")
    run = args.out / task_id
    run.mkdir(mode=0o700)  # never reuse a possibly charged trial

    def ask(role, messages, limit):
        body, media = [], []
        for message in messages:
            content, pictures = parts(message["content"])
            if pictures and message["role"] != "user":
                raise ValueError("media must come from user data")
            body.append({"role":message["role"], "content":content})
            media.extend(pictures)
        return actor(role, body, limit, media=media)

    cmd = [sdk_python(args), "-B", "eval/run.py", str(entry), "--tasks", task_id,
           "--trials", "1", "--attempts", "1", "--out", str(run/"eval"),
           "--tasks-dir", str(args.tasks_dir)]
    with hosted_routes(ask, needs_judge=task["needs_judge"],
                       linux_verifier=sys.platform.startswith("linux")) as (routes, counts):
        env = environment(routes["MODEL_PROXY_URL"], routes["MODEL_PROXY_KEY"], args.sdk)
        env.update(routes)
        with (run/"sdk.log").open("x") as log:
            subprocess.run(cmd, cwd=args.sdk, env=env, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
    result = read_row(run/"eval/results.json", MODEL, task_id)
    if (not counts["solver"] or bool(counts["judge"]) != task["needs_judge"]
            or (task["needs_judge"] and result["judge"] != NEON)):
        raise ValueError("incomplete solver or judge record")
    return dict(task_id=task_id, task_sha256=task["task_sha256"], calls=counts,
                sdk_reward=result["score"], status="awaiting_receipt")


def collect(task, trial, download, slug, expected_run_id, verifier):
    """Join one trusted SDK trial and its verifier with a fresh CLI download."""
    billing = receipt(download, slug)
    run = billing["run_id"]
    if (slug != "smater-ple-" + task["task_id"] or run != expected_run_id
            or trial.get("task_id") != task["task_id"]
            or task["task_sha256"] != trial.get("task_sha256")
            or trial.get("status") != "awaiting_receipt"
            or not trial["calls"]["solver"] or bool(trial["calls"]["judge"]) != task["needs_judge"]):
        raise ValueError("unbound run evidence")
    record = verifier_record(task, verifier, model=billing["model"], run_id=run,
                             judge_run_id=run if task["needs_judge"] else None)
    if record["verifier_reward"]["reward"] != trial["sdk_reward"]:
        raise ValueError("grade and SDK disagree")
    record.update(input_tokens=billing["input_tokens"], output_tokens=billing["output_tokens"],
                  seconds=billing["seconds"], cost_micros=(billing["cost_nanodollars"] + 999)//1000)
    return record


def diagnostic(folder, name):
    billing = receipt(folder, SLUG)
    path, = folder.rglob("*.run.json")
    side = path.parent / name
    if side.is_symlink() or not side.is_file():
        raise ValueError("missing Kaggle diagnostic")
    return billing, json.loads(side.read_text())


def task_source(task_id, sha):
    """A private, pre-provisioned host supplies the project, official kit, worlds and Harbor."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", task_id) or not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise ValueError("invalid hosted task identity")
    return f'''# %%
import kaggle_benchmarks as kbench

# %%
@kbench.task(name="smater-ple-{task_id}")
def smater_ple(llm):
    import argparse
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from smater_rplm.kaggle18 import hosted_trial
    if getattr(llm, "model", None) not in ("google/gemini-4-neon", "gemini-4-neon"):
        return
    with TemporaryDirectory() as work:
        args = argparse.Namespace(sdk=Path("/opt/ple/sdk"), tasks_dir=Path("/opt/ple/tasks"),
                                  out=Path(work))
        trial = hosted_trial(kbench, llm, args, "{task_id}", max_calls=100, expected_hash="{sha}")
        evidence = list((args.out / "{task_id}" / "eval").glob("**/verifier/grade.json"))
        if len(evidence) != 1:
            raise ValueError("Expected a single fresh SDK verifier")
        from smater_rplm.kaggle18 import save_verifier
        save_verifier(evidence[0].parent, trial, Path.cwd())
        return trial["sdk_reward"]

# %%
smater_ple.run(llm=kbench.llm)
'''


def save_verifier(folder, trial, out):
    """Retain only grading signals for private reconciliation. Never export the rubric."""
    grade = json.loads((folder/"grade.json").read_text())
    reward = json.loads((folder/"reward.json").read_text())
    if trial["sdk_reward"] != reward["reward"] or reward["reward"] != grade["reward"]:
        raise ValueError("inconsistent rewards")
    keys = ("task_id", "reward", "valid", "exec_status", "judge_status", "judge_model", "judge_calls")
    safe = {k:grade[k] for k in keys if k in grade}
    if isinstance(grade.get("grades"), list) and grade["grades"]:
        safe["graded_items"] = len(grade["grades"])
    for name, data in [("smater-trial", trial), ("grade", safe), ("reward", {"reward":reward["reward"]})]:
        with (out/(name+".json")).open("x") as f:
            json.dump(data, f, allow_nan=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline Phase 18 PLE staging. No model calls or uploads.")
    parser.add_argument("--sdk", type=Path, default=ROOT/".smater/ple-official")
    parser.add_argument("--tasks-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, help="fresh private CLI runtime download directory")
    parser.add_argument("--core", type=Path, help="fresh private CLI scheduler download directory")
    args = parser.parse_args(argv)
    entry, rows = stage(args)
    checks = {}
    if args.runtime:
        checks["runtime"] = diagnostic(args.runtime, "smater-runtime.json")
    if args.core:
        checks["core"] = diagnostic(args.core, "smater-health.json")
    runtime = checks.get("runtime", (None, {}))[1]
    core = checks.get("core", (None, {}))[1]
    issues = preflight(runtime, core.get("passed") is True and
                       core.get("status")=="DONE" and core.get("calls")==2)
    if not runtime:
        issues = ["Hosted capability test required"]
    summary = report(rows, {r["task_id"]: {"status":"blocked"} for r in rows} if issues else {})
    summary.update(issues=issues, model=NEON, judge_model=NEON,
                   sdk_hashes_verified=len(rows), diagnostics=checks,
                   inputs=sum(r["input_files"] for r in rows),
                   judge_tasks=sum(r["needs_judge"] for r in rows))
    (args.out/"phase18.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.out/"smater_neon_core.py").write_text(smoke_source())
    scripts = args.out / "hosted"
    scripts.mkdir(exist_ok=True)
    for row in rows:
        slug = row["task_id"]
        (scripts / f"smater-ple-{slug}.py").write_text(task_source(slug, row["task_sha256"]))
    print(json.dumps({k:v for k,v in summary.items() if k not in ("tasks","diagnostics")}))
    return summary


if __name__ == "__main__":
    main()
