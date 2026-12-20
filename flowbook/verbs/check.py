"""`flowbook check`: validate the config and the invariants of spec section 10."""

from __future__ import annotations

import sys
from pathlib import Path

from flowbook import invariants


def register(subparsers):
    p = subparsers.add_parser("check", help="validate config, skills, flows, gates and records invariants")
    p.add_argument("--dir", default=".", help="project folder (default: current folder)")
    p.add_argument("--quiet", action="store_true", help="print problems only")
    p.add_argument("--live", action="store_true", help="also compare the records with the live "
                   "agent sessions and git worktrees; reports differences, fixes nothing "
                   "(exit 1: a mismatch, 2: could not check, 3: some checks could not be done)")
    p.add_argument("--events", help="with --live: recorded backend events (JSONL), to find "
                   "agents that exited or crashed")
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
    code = 1 if errors else 0
    if getattr(args, "live", False):
        from flowbook import live
        seen = live.main(Path(args.dir), args.events, args.quiet)
        code = 2 if seen == 2 else code or seen     # 2: could not check; 3: a check could not be done
    elif getattr(args, "events", None):
        print("flowbook: --events is ignored without --live", file=sys.stderr)
    return code
