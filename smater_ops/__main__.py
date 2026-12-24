"""Offline diagnostics and candidate packaging for Smater."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from . import openproject, postgres


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pg = sub.add_parser("postgres", help="Inspect the OpenProject database preconditions")
    pg.add_argument("container")
    pg.add_argument("--context")
    pg.add_argument("--repair", action="store_true", help="Explicitly repair an isolated staging container")
    pg.add_argument("--bundle")
    pg.add_argument("--sha256")
    app = sub.add_parser("project", help="Verify an offline snapshot of an OpenProject listing")
    app.add_argument("snapshot", type=Path)
    app.add_argument("project")
    sub.add_parser("stage", help="Build a new runtime directory from a source checkout").add_argument("directory")
    a = parser.parse_args(argv)
    try:
        if a.command == "postgres":
            result = postgres.preflight(a.container, context=a.context, repair=a.repair,
                                        bundle=a.bundle, sha256=a.sha256)
        elif a.command == "project":
            if a.snapshot.stat().st_size > 16_000_000:
                raise ValueError("Snapshot too large")
            reader = openproject.snapshot_reader(json.loads(a.snapshot.read_text(encoding="utf8")))
            result = asdict(openproject.check_project(reader, a.project, attempts=1))
        else:
            from .release import stage
            result = {"ready":True, "files":len(stage(a.directory))}
    except (ValueError, TypeError, KeyError, OSError, RecursionError) as exc:
        result = {"ready":False, "error":type(exc).__name__}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
