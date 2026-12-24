"""Summarize official SDK replay results in a clean research report."""
import csv
import hashlib
import json
import os
from pathlib import Path
from statistics import mean

from examples.codex_eval26 import ROOT, RUN, write


def totals(rows):
    values = [r["score"] for r in rows if r["score"] is not None]
    return dict(assigned=len(rows), measured=len(values), mean=mean(values) if values else None)


def merge(entries):
    results = {}
    for row in entries:
        k = row["id"]
        if k in results and results[k]["measured"]:
            if row["measured"]:
                raise ValueError(f"multiple completed scores for {k}")
            continue
        if row["measured"] != (row["score"] is not None):
            raise ValueError("unmeasured rewards must be null")
        if row["measured"] and not 0 <= row["score"] <= 1:
            raise ValueError("outside normalized scale")
        results[k] = row
    return results


def diagnostics(folder):
    metrics = {}
    for fname in ("grade.json", "metrics.json"):
        path = folder/fname
        if not path.is_file():
            continue
        data = json.loads(path.read_bytes())
        for source in (data, data.get("metrics", {})):
            if not isinstance(source, dict):
                continue
            for k in ("valid", "mean_p", "parseable_rate", "hard_pass_rate", "hard_rate",
                      "full_compliance_rate", "physical_hard_pass_rate", "mean_gated_objective",
                      "register_found", "register_precision", "register_recall_hard",
                      "register_recall_all", "register_rows", "judge_calls", "package_total_usd"):
                if isinstance(source.get(k), (bool, int, float)):
                    metrics[k] = source[k]
    return metrics


def collect():
    from examples.continue_codex import Continuation, SolveQueue, ple
    queue = SolveQueue(ple.DEFAULT)
    _, _, _, journal = Continuation(queue, ple.INPUT).read(verify=True)
    manifest, state = queue.read()
    checked = json.loads((RUN/"manifest.json").read_bytes())["tasks"]
    records = [dict(item=r, seal=r["seal"]) for r in state["sealed"]]+journal["outcomes"]
    batch = []
    for f in sorted(RUN.glob("*/scores.json")):
        for r in json.loads(f.read_bytes()):
            batch.append(dict(r,batch=f.parent.name))
    results = merge(batch)
    if results.keys()-{r["id"] for r in checked.values()}:
        raise ValueError("unexpected evaluation task")
    rows = []
    for n,record in enumerate(records,1):
        item = record["item"]
        k = item["id"]
        row = dict(number=n, task=k, mode=item["grading"], score=None,
                   status="startup skip", seal=record.get("seal"))
        if "seal" in record:
            meta = checked[str(n)]
            if meta["seal"]!=record["seal"] or k!=meta["id"]:
                raise ValueError("replay manifest changed")
            src = queue.folder(item)/"replay"/k
            def files(base):
                return {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in base.rglob("*") if p.is_file()}
            if files(src)!=files(RUN/"replay"/k):
                raise ValueError("replay copy mismatch")
            current=results.get(k, {})
            row.update(status="pending",batch=current.get("batch"))
            if current.get("measured"):
                trial=Path(current["trial"]).resolve()
                trial.relative_to(RUN)
                if not (trial/"result.json").is_file():
                    raise ValueError("missing verifier receipt")
                row.update(status="measured",score=current["score"],reward=current["reward"],
                           trial=str(trial.relative_to(ROOT)),diagnostics=diagnostics(trial/"verifier"))
            elif current.get("kind","not run")!="not run":
                row.update(status="unmeasured",failure=current["kind"])
        rows.append(row)
    if len(rows)!=29 or len(checked)!=26:
        raise ValueError("campaign incomplete")
    return rows,manifest["pin"]


def pct(x):
    return "—" if x is None else f"{x:.2%}"


def main():
    rows,pin=collect()
    sealed = [r for r in rows if r["seal"]]
    overall=totals(sealed)
    groups={m:totals([r for r in sealed if r["mode"]==m])
            for m in ("checks","checks-judge","rubric")}
    path=ROOT/"reports"/"ple-codex29"
    path.mkdir(exist_ok=True,parents=True)
    write(path/"results.json",dict(solve_source_pin=pin,judge="Independent Codex, local development",
                                  sealed=overall,groups=groups,tasks=rows))
    with (path/"scores.csv").open("w",newline="") as out:
        keys="number task mode status score reward batch seal".split()
        wr=csv.DictWriter(out,fieldnames=keys,extrasaction="ignore")
        wr.writeheader()
        wr.writerows(rows)
    lines=[
        "# Smater RPLM · PLE development evaluation",
        "",
        f"**{overall['measured']}/26 sealed submissions measured**. The arithmetic mean of measured SDK scores is **{pct(overall['mean'])}**.",
        "",
        "Tasks 10, 11 and 26 stopped during solver startup. They have no replay or score. Task 28 was sealed with a letter and a missing OpenProject ticket.",
        "The mean excludes unmeasured entries. A measured zero counts. Scores use the SDK's normalized result, including the supplied paper rescoring where applicable.",
        "",
        "| Mode | Measured / sealed | Mean |","| --- | ---: | ---: |",
        *[f"| {m} | {s['measured']} / {s['assigned']} | {pct(s['mean'])} |" for m,s in groups.items()],
        "",
        "## Task results","",
        "| # | Task | Mode | Status | Normalized score |","| ---: | --- | --- | --- | ---: |",
        *[f"| {r['number']} | {r['task']} | {r['mode']} | {r['status']} | {pct(r['score'])} |" for r in rows],
        "", "## How to interpret the run", "",
        "The local PLE SDK replayed the saved files in new Harbor trials. Its verifiers produced the scores. An independent Codex judge responded to the SDK's judge prompts via a private local relay. Model judgments are development estimates. This run has no leaderboard standing.",
        "All 26 replay copies match the sealed submissions byte for byte. This comparison tests integrity only. The replay runtime covers capture and grading and cannot measure the original reasoning time or token spend.",
        "",
        "## Design checks worth revisiting","",
        "The two routing tasks and the data center site model scored above 90%. The SDK reported zero hard pass rate for tasks 4, 5, 15, 17, 18, 19, 21, 22 and 29, despite accepting the submissions for grading. Task 20 also reported zero hard rate.",
        "Task 29 illustrates the distinction. The verifier reproduced a $150,567.80 cable package and measured 100% precision and 96% hard recall in the register. One hard requirement lacked a matching register entry. Its narrative also lacked explicit justifications required by the three judge questions. Task 5 separately failed physical hard checks. Both documentation coverage and engineering verification need their own gates.",
        "", "See [scores.csv](scores.csv) for the table and [results.json](results.json) for unrounded scores, selected diagnostics and replay identifiers.",
    ]
    (path/"README.md").write_text("\n".join(lines)+"\n")
    print(overall, groups)


if __name__=="__main__":
    main()
