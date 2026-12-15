"""`flowbook human reopen <task> [--entry stage] [--repo ...] --reason ...`: `task.reopened`
(spec §8.6). The repos default to the current list."""

from .. import machine as M
from ..humankit import action, kind, pinned_cfg
from ..verbkit import kv


def _args(p):
    p.add_argument("--entry", help="the stage to start at (default: rounds.entry, else the first)")
    p.add_argument("--repo", action="append", default=[],
                   help="id=..,path=..,worktree=..,branch=..,target=..,base=.. (home first)")
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    flow = M.flow_def(pinned_cfg(ctx, st), st["flow"])
    entry = a.entry or (flow.get("rounds") or {}).get("entry") or flow["stages"][0]["id"]
    repos = [kv(r) for r in a.repo] if a.repo else st["repos"]
    return action(ctx, st, a, "task.reopened", {"round": st["round"] + 1, "entry_stage": entry,
                                                "repos": repos})


register = kind("reopen", "task.reopened (human)", _args, bound, lambda a: {"reason": a.reason})
