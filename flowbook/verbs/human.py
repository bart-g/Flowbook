"""`flowbook human`: every human-only action (spec §7.1, §11.2), through the human channel.

Each action is one module in `flowbook/human_kinds/` (see `flowbook.humankit` for the interface).
This verb discovers them, adds `--code` to each, and runs the channel:

1. Read the state and compute what the human approves (`bound`): the event type, the arguments
   and the current stamp. Plan the event once, so a refusal comes before any typing.
2. The channel. Without `--code`: the tty challenge (§7.2), which shows what is approved and runs
   before the records lock. With `--code`: the one-time code channel (§7.3).
3. Write through the kind, with a guard that runs under the lock: it refuses when anything the
   human approved changed since step 1, and for a code adds `approval.code_used` to the batch.

No flag or environment variable makes a human-only event: the typed challenge or a valid code is
needed. Limit (§7.4): an agent running as the same OS user that sets out on purpose to fake a
terminal is not stopped by the tty check; a code sent to a place agents cannot read is the
strongest option in v1.
"""

import sys

from .. import channel, humankit, ops, project, records, stamp
from ..config import ConfigError
from ..machine import Refused


def register(subparsers):
    p = subparsers.add_parser(
        "human", help="human-only actions: answered on your own terminal or with a one-time code",
        description="Human-only actions (spec section 7). Each one is accepted only after you "
        "type a fresh challenge on your own terminal, or with a one-time code shown to you by "
        "the notify adapter. This stops an agent that runs such a command by mistake or as an "
        "ordinary step. It does not stop an agent running as your OS user that sets out on "
        "purpose to fake a terminal; a code sent to a place agents cannot read is the strongest "
        "option in v1.")
    sub = p.add_subparsers(dest="human_kind", metavar="<action>", required=True)
    for kp in humankit.register_kinds(sub).values():
        kp.add_argument("--code", help="the one-time code from the notify message (§7.3)")
        kp.set_defaults(func=run)


def _reader(root, cfg):
    return ops.Context(root=root, config=cfg, actor={"kind": "hook", "id": "reader"})


def run(args):
    try:
        root, cfg = project.load_project()
        reader = _reader(root, cfg)
        st = ops.load(reader, args.id)
        if not st["exists"]:
            raise Refused(f"task {args.id} does not exist")
        act = args.bound(reader, st, args)
        act.stamp = channel.safe_stamp(ops._env(reader, args.id, st)) \
            if act.stamp_bound() else None
        text = args.human_text(args) if getattr(args, "human_text", None) else {}
        humankit.preflight(reader, st, act, text)
        if args.code:
            adapter = channel.load_notify(root, cfg)
            if adapter is None:
                raise Refused("no notify adapter is configured (pack.notify), so only the tty "
                              "channel exists (§7.3); nothing written")
            actor, ch = {"kind": "human", "id": str(adapter.target_id())}, "code"
        else:
            timeout = (cfg.get("approval") or {}).get("tty_timeout_s", 120)
            actor, ch = channel.tty_check(channel.describe(act), timeout), "tty"
        ctx = ops.Context(root=root, config=cfg, actor=actor, channel=ch)
        ctx.guard = channel.Guard(act, args.code)
        args.action = act
        return args.human_action(ctx, args)
    except Refused as e:
        print(f"flowbook: refused: {e}", file=sys.stderr)
        return 2
    except (project.ProjectError, records.RecordError, stamp.StampError, ConfigError) as e:
        print(f"flowbook: error: {e}", file=sys.stderr)
        return 1
