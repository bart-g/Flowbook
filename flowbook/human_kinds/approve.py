"""`flowbook human approve <task> [gate]`: answer a pending gate `yes` (spec §6.1, §8.2)."""

from ..humankit import action, gate_name, kind


def _args(p):
    p.add_argument("gate", nargs="?", help="the gate; may be left out when one is pending")
    p.add_argument("--comment", default="")


def bound(ctx, st, a):
    return action(ctx, st, a, "gate.answered", {"gate": gate_name(st, a.gate), "answer": "yes"})


register = kind("approve", "gate.answered yes (human)", _args, bound,
                lambda a: {"comment": a.comment})
