"""`flowbook record evidence`: one file of the running attempt as evidence (spec §4.3).

The CLI computes `sha256`, `bytes` and `stamp` itself; no option takes them.
"""

from .. import ops, stamp
from ..verbkit import run

KINDS = ("output", "check", "log", "external")
RESULTS = ("pass", "fail", "info")


def _evidence(c, a):
    kind = a.kind or ("check" if a.check else "log")
    ev = ops.record_evidence(c, a.id, a.file, kind=kind, check=a.check, result=a.result)[-1]
    d = ev["data"]
    what = f"check {d['check']} = {d['result']}" if d.get("check") else d["kind"]
    print(f"{a.id}: recorded {d['path']} ({what}) sha256 {d['sha256'][:12]} "
          f"stamp {stamp.short(d['stamp'])}")


def register(subparsers):
    e = subparsers.add_parser("evidence", help="evidence.added for a file in the staging folder")
    e.add_argument("id")
    e.add_argument("file", help="path relative to the running attempt's staging folder")
    e.add_argument("--kind", choices=KINDS,
                   help="default: check with --check, log without")
    e.add_argument("--check", help="check name, for example tests or lint")
    e.add_argument("--result", choices=RESULTS, help="needed with --check")
    e.set_defaults(func=run(_evidence))
