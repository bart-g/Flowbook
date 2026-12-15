"""`flowbook record raise <task> --to <level> --reason ...` or `--signal <name>`: `level.raised`
(spec §6.2, §6.3). Any agent may raise; only a human lowers (`flowbook human lower`).

With `--signal`, the CLI looks the signal up in `raise_triggers` and writes the raise itself, with
`trigger` set and the reporting agent named in the reason (§6.3). A trigger never lowers."""

from .. import levels, ops
from ..humankit import pinned_cfg
from ..machine import Refused
from ..verbkit import run


def _raise(c, a):
    if bool(a.to) == bool(a.signal):
        raise Refused("give --to <level> with --reason, or --signal <name>")

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {a.id} does not exist")
        if c.actor["kind"] == "worker" and st["worker"] != c.actor["id"]:
            raise Refused(f"task {a.id} is not assigned to worker {c.actor['id']!r}")
        if a.signal:
            return [levels.signal_raise(pinned_cfg(c, st), st, a.signal, c.actor)]
        if not a.reason:
            raise Refused("a raise needs --reason")
        return [ops._ev(c, "level.raised", {"from": st["level"], "to": a.to, "reason": a.reason})]
    evs = ops._transact(c, a.id, build)
    raised = next(e for e in evs if e["type"] == "level.raised")["data"]
    gates = [e["data"]["gate"] for e in evs if e["type"] == "gate.requested"]
    print(f"{a.id}: level raised {raised['from']} -> {raised['to']}"
          + (f"; gate requested: {', '.join(gates)}" if gates else ""))


def register(subparsers):
    p = subparsers.add_parser("raise", help="level.raised: raise the level, or report a signal")
    p.add_argument("id")
    p.add_argument("--to", help="the higher level")
    p.add_argument("--reason")
    p.add_argument("--signal", help="a signal named in raise_triggers, for example "
                                    "unclear_root_cause")
    p.set_defaults(func=run(_raise))
