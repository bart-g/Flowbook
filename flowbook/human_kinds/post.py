"""`flowbook human post <task> <n> [<n> ...]`: approve outbox drafts by number (spec §7.1, §8.9).

A kind under the `human` verb (owned by T07). It writes `outbox.approved` for exactly the numbers
given. A yes without numbers is refused. Nothing is posted: posting is a pack adapter.

Interface with T07's verb:
- `human_action(ctx, args)` does the approval. The verb calls it only after its human-channel check
  (§7.2 tty, §7.3 code), with a context whose actor is the human and whose channel is `tty` or
  `code`. The state machine refuses any other context.
- `func(args)` is what runs without T07's verb. It refuses: there is no human channel yet, and this
  kind never builds a human context itself.
"""

import sys

from .. import outbox
from ..machine import Refused


def human_action(ctx, args):
    try:
        ev = outbox.approve(ctx, args.id, args.numbers)
    except Refused as e:
        print(f"flowbook: refused: {e}", file=sys.stderr)
        return 2
    ns = ", ".join(str(d["n"]) for d in ev["data"]["drafts"])
    print(f"{args.id}: approved drafts {ns}")
    return 0


def _no_channel(args):
    print("flowbook: refused: outbox.approved is human-only and needs the human channel "
          "(tty or code), which the `human` verb provides; nothing approved", file=sys.stderr)
    return 2


def register(subparsers):
    p = subparsers.add_parser("post", help="outbox.approved: approve drafts by number (human)")
    p.add_argument("id")
    p.add_argument("numbers", nargs="*", help="the draft numbers, for example: 1 3")
    p.set_defaults(func=_no_channel, human_action=human_action)
