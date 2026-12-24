"""Report local regression evidence and the official kit inventory separately."""
from collections import Counter
from pathlib import Path
import json
import shutil
import yaml

from .domain_audit import run


def dev_inventory(kit):
    path = Path(kit) / "eval/dev_set.yaml"
    report = {"score":None,"graded":0,"status":"NOT_RUN",
              "docker_cli":bool(shutil.which("docker"))}
    if not path.exists():
        return report | {"reason":"kit missing"}
    data = yaml.safe_load(path.read_text())
    tasks = data["tasks"]
    return report | {"dev_tasks":len(tasks),"source":data["tasks_repo"],
        "domains":dict(Counter(t["domain"] for t in tasks)),
        "grading":dict(Counter(t["grading"] for t in tasks)),
        "inventory":[{"id":t["id"],"domain":t["domain"],"status":"NOT_RUN"} for t in tasks]}


def evaluate(directory, kit):
    """This is a local test battery, never an official benchmark score."""
    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    results = {"local":run(),"official":dev_inventory(kit)}
    (directory/"results.json").write_text(json.dumps(results,indent=2,allow_nan=False))
    return results
