"""`flowbook human cancel <task> --reason ...`: `task.cancelled` (spec §8.2, §8.6). The batch also
aborts a running attempt, withdraws pending gates and withdraws every draft not yet posted."""

from ..humankit import action, kind


def _args(p):
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    return action(ctx, st, a, "task.cancelled", {})


register = kind("cancel", "task.cancelled (human; agents use `task cancel`)", _args, bound,
                lambda a: {"reason": a.reason})
