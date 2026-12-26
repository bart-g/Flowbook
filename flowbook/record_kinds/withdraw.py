"""`flowbook record withdraw <task> <n> --reason ...`: `outbox.withdrawn` (spec §3.4, §8.9;
decision M2-24). A worker or the manager takes back a draft that is not posted yet. The file stays
on disk, and its number is never used again."""

from .. import ops, outbox
from ..machine import Refused
from ..verbkit import run


def _withdraw(c, a):
    [n] = outbox.parse_numbers([a.n])
    if not a.reason.strip():
        raise Refused("a withdrawal needs a reason")
    ops.append(c, a.id, "outbox.withdrawn", {"n": n, "reason": a.reason})
    print(f"{a.id}: draft {n} withdrawn")


def register(subparsers):
    p = subparsers.add_parser("withdraw", help="outbox.withdrawn: take back an unposted draft")
    p.add_argument("id")
    p.add_argument("n", help="the draft number")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=run(_withdraw))
