"""Render a submission draft from the same Git tree as its linked evidence."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()

def render():
    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise SystemExit("Render the draft from a clean checkout.")
    base = "https://github.com/mkrishna793/PRLM-harnres"
    doc = git("show", f"{sha}:writeup/kaggle.md")
    if len(sha) != 40 or doc.count("{{COMMIT_SHA}}") != 1:
        raise SystemExit("Expected one full commit marker.")
    doc = doc.replace("{{COMMIT_SHA}}",sha)
    for name in ("architecture.png","score-vs-decisions.png","coverage.png","observations.csv","coverage.csv"):
        git("rev-parse","--verify",f"{sha}:writeup/{name}")
        view = "raw" if name.endswith(".png") else "blob"
        doc = doc.replace(f"]({name})", f"]({base}/{view}/{sha}/writeup/{name})")
    if len(doc.split()) > 2000:
        raise SystemExit("Writeup exceeds the word limit.")
    if not (ROOT/'artifacts/manifest.json').is_file():
        print("Draft only. A qualifying artifact export is still missing.", file=sys.stderr)
    return doc

if __name__=="__main__":
    print(render())
