"""`flowbook check`: validate the config and the invariants of spec section 10."""

from __future__ import annotations

from pathlib import Path

from flowbook import invariants


def register(subparsers):
    p = subparsers.add_parser("check", help="validate config, skills, flows, gates and records invariants")
    p.add_argument("--dir", default=".", help="project folder (default: current folder)")
    p.add_argument("--quiet", action="store_true", help="print problems only")
    p.set_defaults(func=run)


def run(args) -> int:
    problems, skipped = invariants.run_all(Path(args.dir))
    for p in problems:
        print(p)
    errors = sum(1 for p in problems if p.severity == "error")
    warnings = sum(1 for p in problems if p.severity == "warning")
    notices = len(problems) - errors - warnings
    if not args.quiet:
        for cid, waits in skipped:
            print(f"SKIP {cid}: waits for {waits}")
        print(f"{errors} error(s), {warnings} warning(s)"
              + (f", {notices} notice(s)" if notices else ""))
    return 1 if errors else 0
