"""`flowbook record approval <human action> <task> <args>`: the `approval request` of spec §7.3.

Any actor may ask for a one-time code for one human-only action. The CLI records
`approval.code_issued` with only the code's SHA-256, its expiry and what it is bound to (task,
event type, arguments, stamp), and hands the code to the pack's notify adapter. The code is never
printed and never written to the records. The human approves by giving that code; whoever types
it runs `flowbook human <action> ... --code <code>` with the same arguments.

The arguments are those of `flowbook human <action>`; the same kind code computes what is bound,
so a code matches only the action it was issued for. One code per answer: a `yes` code does not
answer `changes`, and each `back` target or lowering needs its own request."""

from .. import channel
from ..humankit import register_kinds
from ..verbkit import run


def _request(c, a):
    target, act = channel.issue(c, a.id, a.bound, a)
    print(f"{a.id}: a one-time code for {act.type} was sent to {target}; it is not shown here.\n"
          f"{channel.describe(act)}")


def register(subparsers):
    p = subparsers.add_parser("approval", help="approval request: a one-time code for one "
                                               "human-only action, sent to the human (§7.3)")
    sub = p.add_subparsers(dest="approval_action", metavar="<human action>", required=True)
    for kp in register_kinds(sub).values():
        kp.set_defaults(func=run(_request))
