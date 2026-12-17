"""Helpers for the `human` kinds (T07). A kind module in `flowbook/human_kinds/` has
`register(subparsers)`, which adds its parser and sets three defaults:

- `bound(ctx, st, args)` -> `channel.Action`: the event type and the arguments the human
  approves, computed from the state. Used before the challenge (to show it), by `record approval`
  (to bind a code) and, under the lock, by the guard (to check nothing changed).
- `human_action(ctx, args)`: writes the event. `ctx` is the human on channel `tty` or `code`
  with a guard; `args.action` is the action the human approved. Returns the exit code.
- `func`: refuses. Only the `human` verb (and `record approval`) replace it.
"""

import importlib
import pkgutil
import sys

from . import machine as M
from . import ops
from .channel import Action
from .machine import Refused


def discover_kinds():
    """The names of the kind modules in `flowbook/human_kinds/`, sorted."""
    from . import human_kinds
    return sorted(m.name for m in pkgutil.iter_modules(human_kinds.__path__)
                  if not m.name.startswith("_"))


def register_kinds(sub):
    """Register every human kind on `sub`; used by the `human` verb and by `record approval`."""
    for name in discover_kinds():
        importlib.import_module(f"flowbook.human_kinds.{name}").register(sub)
    return sub.choices


def refuse_without_verb(args):
    print("flowbook: refused: this action is human-only and needs the human channel (tty or "
          "code), which the `human` verb provides; nothing written", file=sys.stderr)
    return 2


def pinned_cfg(ctx, st):
    return ctx.config if st["config_version"] == ctx.version \
        else ctx.records.load_snapshot(st["config_version"])


def labels(ctx, st):
    try:
        flow = M.flow_def(pinned_cfg(ctx, st), st["flow"])
        return {k: g.get("label") for k, g in M.gates_of(flow).items()}
    except Refused:
        return {}


def action(ctx, st, args, type_, data):
    return Action(args.id, type_, data, title=st.get("title"), labels=labels(ctx, st))


def gate_effects(old_cfg, old_flow, old_level, new_cfg, new_flow, new_level):
    """The `effects` line a migrate or retype preview shows (decision M1-14, review R4-N1): the
    gates that stop applying and the gates that start applying. Empty when a flow is unknown
    (the action is refused anyway; preflight says why)."""
    try:
        old = set(M.active_gates(old_cfg, M.flow_def(old_cfg, old_flow), old_level))
        new = set(M.active_gates(new_cfg, M.flow_def(new_cfg, new_flow), new_level))
    except Refused:
        return []
    return [f"gates that stop applying: {', '.join(sorted(old - new)) or 'none'}; "
            f"gates that start applying: {', '.join(sorted(new - old)) or 'none'}"]


def template_effects(old_cfg, new_cfg):
    """The preview line of a migrate or retype that changes the task's brief template."""
    if M.template_changed(old_cfg, new_cfg):
        return ["changes the brief template (later briefs of this task use the live one)"]
    return []


def gate_name(st, given):
    pending = sorted(st["pending"])
    if given:
        if given not in pending:
            raise Refused(f"gate {given} is not pending (pending: {', '.join(pending) or 'none'})")
        return given
    if len(pending) == 1:
        return pending[0]
    if not pending:
        raise Refused("no gate is pending")
    raise Refused(f"several gates are pending ({', '.join(pending)}); name one")


def preflight(ctx, st, act, text):
    """Plan the event once before the challenge, so a refusal comes before the human types."""
    env = ops._env(ctx, act.task, st)
    data = dict(act.args, **text)
    if act.type in ops.CLI_STAMPED:
        data["stamp"] = act.stamp
    ev = {"type": act.type, "actor": {"kind": "human", "id": "preview"}, "channel": "tty",
          "data": data}
    M.plan(st, [ev], ctx.records.load_snapshot, env)


def summary(act):
    return ", ".join(f"{k} {v}" for k, v in sorted(act.args.items())
                     if not isinstance(v, (list, dict)))


def kind(name, help_, add_args, bound, text=lambda a: {}):
    """A kind whose event is its bound arguments plus free text (`text(args)`)."""

    def human_action(ctx, args):
        act = args.action
        ops.append(ctx, args.id, act.type, dict(act.args, **text(args)))
        print(f"{args.id}: {act.type} recorded ({summary(act)})")
        return 0

    def register(subparsers):
        p = subparsers.add_parser(name, help=help_)
        p.add_argument("id")
        add_args(p)
        p.set_defaults(func=refuse_without_verb, human_action=human_action, bound=bound,
                       human_text=text)
        return p
    return register
