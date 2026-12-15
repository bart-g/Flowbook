"""`flowbook human migrate <task> --reason ...`: `task.config_migrated` to the live config (spec
§8.2 "Config version"). Gates the new config makes inactive are withdrawn; newly active gates
after a done stage are requested."""

from .. import machine as M
from ..humankit import action, gate_effects, kind, pinned_cfg
from ..machine import Refused


def _args(p):
    p.add_argument("--reason", required=True)


def bound(ctx, st, a):
    if st["config_version"] == ctx.version:
        raise Refused(f"task {a.id} already runs on the live config")
    act = action(ctx, st, a, "task.config_migrated", {"from": st["config_version"],
                                                      "to": ctx.version})
    act.effects = effects(pinned_cfg(ctx, st), ctx.config, st)
    return act


def effects(old_cfg, new_cfg, st):
    """What the human must see before confirming (decision M1-14): a level the migration removes,
    a changed brief template, and the gates that stop or start applying."""
    out = []
    level = st["level"]
    if level is not None and M.level_names(new_cfg) is None:
        out.append(f"removes level {level} (the live config has no levels)")
        level = None
    if M.template_changed(old_cfg, new_cfg):
        out.append("changes the brief template (later briefs of this task use the live one)")
    return out + gate_effects(old_cfg, st["flow"], st["level"], new_cfg, st["flow"], level)


register = kind("migrate", "task.config_migrated (human)", _args, bound,
                lambda a: {"reason": a.reason})
