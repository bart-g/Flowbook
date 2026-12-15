"""`flowbook human post <task> <n> [<n> ...]`: approve outbox drafts by number (spec §7.1, §8.9).

A kind under the `human` verb (owned by T07). It writes `outbox.approved` for exactly the numbers
given. A yes without numbers is refused. Nothing is posted: posting is a pack adapter.

Interface with T07's verb (see `flowbook.humankit`):
- `bound(ctx, st, args)` names what the human approves: the draft numbers and the SHA-256 of each
  file now. The verb shows it before the tty challenge, `record approval post` binds a code to
  it, and the guard under the lock refuses if any file changed since.
- `human_action(ctx, args)` does the approval. The verb calls it only after its human-channel check
  (§7.2 tty, §7.3 code), with a context whose actor is the human and whose channel is `tty` or
  `code`. The state machine refuses any other context.
- `func(args)` is what runs without the verb. It refuses; this kind never builds a human context.
"""

import os
import sys

from .. import ops, outbox
from ..humankit import action
from ..machine import Refused


def bound(ctx, st, args):
    numbers = outbox.parse_numbers(args.numbers)
    tdir = ctx.records.task_dir(args.id)
    drafts = []
    for n in numbers:
        p = os.path.join(tdir, f"outbox/{n}.md")
        drafts.append({"n": n, "sha256": ops._sha_file(p) if os.path.isfile(p) else None})
    return action(ctx, st, args, "outbox.approved", {"drafts": drafts})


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
    p.set_defaults(func=_no_channel, human_action=human_action, bound=bound)
