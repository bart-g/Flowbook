"""`flowbook human criteria <task> --criteria ... --reason ...`: `task.criteria_changed`; the
list given replaces the acceptance criteria (spec §3.4)."""

from ..humankit import action, kind


def _args(p):
    p.add_argument("--criteria", action="append", required=True, help="one criterion; repeat")
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    return action(ctx, st, a, "task.criteria_changed", {"criteria": list(a.criteria)})


register = kind("criteria", "task.criteria_changed (human)", _args, bound,
                lambda a: {"reason": a.reason})
