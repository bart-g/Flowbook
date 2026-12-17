"""`flowbook human retype <task> <flow> [--level L] --reason ...`: `task.retyped` (spec §8.5).

The task moves to the live config. Done stages of the old flow map to stages of the new flow with
the same id when the latest attempt in this round recorded every output the new stage requires,
with the SHA-256 unchanged. The cursor is the first new stage that is not done. A gate `yes` is
carried only when the new flow has that gate after a mapped stage and the answer's stamp is still
fresh. The batch withdraws pending gates first, and after `task.retyped` holds the level event and
a new request for each other active gate before the cursor (`machine.plan`)."""

from .. import machine as M
from .. import ops
from ..humankit import action, gate_effects, pinned_cfg, refuse_without_verb, template_effects


def retype_data(ctx, st, env, to_flow, to_level):
    return M.retype_data(st, pinned_cfg(ctx, st), ctx.config, ctx.version, to_flow, to_level,
                         env)


def bound(ctx, st, a):
    act = action(ctx, st, a, "task.retyped",
                 retype_data(ctx, st, ops._env(ctx, a.id, st), a.to_flow, a.level))
    # Shown before confirming, as for a migrate: a changed brief template, and which gates the
    # retype (and a new level) stops or starts applying (review R4-N1).
    old = pinned_cfg(ctx, st)
    act.effects = template_effects(old, ctx.config) + gate_effects(
        old, st["flow"], st["level"], ctx.config, a.to_flow, a.level or st["level"])
    return act


def human_action(ctx, args):
    def build(st, env):
        d = retype_data(ctx, st, env, args.to_flow, args.level)
        d["reason"] = args.reason
        return [ops._ev(ctx, "task.retyped", d)]
    ops._transact(ctx, args.id, build)
    st = ops.load(ctx, args.id)
    print(f"{args.id}: retyped to {st['flow']}; cursor {st['cursor_stage'] or 'at end'}; "
          f"gates pending: {', '.join(sorted(st['pending'])) or '-'}")
    return 0


def register(subparsers):
    p = subparsers.add_parser("retype", help="task.retyped (human)")
    p.add_argument("id")
    p.add_argument("to_flow")
    p.add_argument("--level", help="needed when the new flow does not support the task's level")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=refuse_without_verb, human_action=human_action, bound=bound,
                   human_text=lambda a: {"reason": a.reason})
    return p
