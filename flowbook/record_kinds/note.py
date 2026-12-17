"""`flowbook record note <task> "<text>" [--kind decision]`: `note.added` (spec §3.4).
Any agent may write it, on a closed task too (§8.2). The text is kept as given."""

from .. import ops
from ..machine import Refused
from ..verbkit import run

TEXT_MAX = 4000      # characters in a note


def _note(c, a):
    if not a.text.strip():
        raise Refused("the note is empty")
    if len(a.text) > TEXT_MAX:
        raise Refused(f"the note is {len(a.text)} characters; the limit is {TEXT_MAX}")

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {a.id} does not exist")
        return [ops._ev(c, "note.added", {"kind": a.kind, "text": a.text})]
    ops._transact(c, a.id, build)
    print(f"{a.id}: {a.kind} recorded" if a.kind == "decision" else f"{a.id}: note recorded")


def register(subparsers):
    p = subparsers.add_parser("note", help="note.added: a note or a decision")
    p.add_argument("id")
    p.add_argument("text", help=f"the note, in one argument (at most {TEXT_MAX} characters)")
    p.add_argument("--kind", choices=("note", "decision"), default="note")
    p.set_defaults(func=run(_note))
