"""`flowbook human posted <task> <n> --ref <ref>`: `outbox.posted` (spec §3.4, §8.9; decision
M2-24). The human says that an approved draft was posted, and where. Nothing is posted here.
`human post` is the step before it: it approves the draft. The SHA-256 comes from the record; the
state machine compares it with the file."""

from .. import outbox
from ..humankit import action, kind
from ..machine import Refused


def _args(p):
    p.add_argument("n", help="the draft number")
    p.add_argument("--ref", required=True, help="where it was posted, for example a link")


def bound(ctx, st, a):
    [n] = outbox.parse_numbers([a.n])
    if not a.ref.strip() or not a.ref.isprintable():     # it is shown before the challenge
        raise Refused("--ref must be one line of plain text that says where the draft was posted")
    sha = st["outbox"].get(str(n), {}).get("sha256")
    return action(ctx, st, a, "outbox.posted", {"n": n, "sha256": sha, "ref": a.ref})


register = kind("posted", "outbox.posted: say that an approved draft was posted (human)", _args,
                bound)
