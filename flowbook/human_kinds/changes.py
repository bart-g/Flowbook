"""`flowbook human changes <task> [gate]`: answer a pending gate `changes`: run the stage again."""

from ..humankit import action, gate_name, kind


def _args(p):
    p.add_argument("gate", nargs="?", help="the gate; may be left out when one is pending")
    p.add_argument("--comment", default="")


def bound(ctx, st, a):
    return action(ctx, st, a, "gate.answered", {"gate": gate_name(st, a.gate),
                                                "answer": "changes"})


register = kind("changes", "gate.answered changes (human)", _args, bound,
                lambda a: {"comment": a.comment})
