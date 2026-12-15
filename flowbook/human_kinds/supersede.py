"""`flowbook human supersede <task> <by> --reason ...`: `task.closed` with resolution
`superseded` (spec §3.4, §8.2)."""

from ..humankit import action, kind


def _args(p):
    p.add_argument("superseded_by", help="the task that replaces this one")
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    return action(ctx, st, a, "task.closed", {"resolution": "superseded",
                                              "superseded_by": a.superseded_by})


register = kind("supersede", "task.closed superseded (human)", _args, bound,
                lambda a: {"reason": a.reason, "stamp": None})
