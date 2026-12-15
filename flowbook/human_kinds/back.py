"""`flowbook human back <task> <stage> [--gate g]`: answer a pending gate `back` to a named
earlier stage (spec §8.2). Each `back` target needs its own code (§7.3 point 3)."""

from ..humankit import action, gate_name, kind


def _args(p):
    p.add_argument("back_to", help="the gate's stage or an earlier one")
    p.add_argument("--gate", help="the gate; may be left out when one is pending")
    p.add_argument("--comment", default="")


def bound(ctx, st, a):
    return action(ctx, st, a, "gate.answered", {"gate": gate_name(st, a.gate), "answer": "back",
                                                "back_to": a.back_to})


register = kind("back", "gate.answered back to a stage (human)", _args, bound,
                lambda a: {"comment": a.comment})
