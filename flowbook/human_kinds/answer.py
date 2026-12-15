"""`flowbook human answer <task> <n> <answer ...>`: `question.answered`, not relayed (spec §3.4).
A manager relaying the human's words records `relayed: true` instead; that is not proof."""

from ..humankit import action, kind
from ..machine import Refused


def _args(p):
    p.add_argument("n", type=int, help="the question number")
    p.add_argument("answer", nargs="+")


def bound(ctx, st, a):
    q = st["questions"].get(str(a.n))
    if q is None or q["answered"]:
        raise Refused(f"question {a.n} is not open")
    return action(ctx, st, a, "question.answered", {"n": a.n, "answer": " ".join(a.answer),
                                                    "relayed": False})


register = kind("answer", "question.answered (human)", _args, bound)
