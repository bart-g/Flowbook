"""`flowbook human lower <task> <level> --reason ...`: `level.lowered` (spec §6.2, §8.4). Pending
gates the lower level makes inactive are withdrawn in the same batch."""

from ..humankit import action, kind
from ..machine import Refused


def _args(p):
    p.add_argument("to", help="the lower level")
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    if st["level"] is None:
        raise Refused("this project has no levels")
    return action(ctx, st, a, "level.lowered", {"from": st["level"], "to": a.to})


register = kind("lower", "level.lowered (human)", _args, bound, lambda a: {"reason": a.reason})
