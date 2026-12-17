"""`flowbook record answer <task> <n> "<the human's words>"`: a relayed `question.answered`
(spec §3.4, §7.1). Only the manager may write it, and it is always recorded `relayed: true`.

The words are kept exactly as given: one argument, not trimmed, not joined. A relayed answer is
the manager's word that the human answered; nothing proves it. Scorecards count relayed answers
apart. An answer the human gives directly goes through `flowbook human answer`, which is the only
way to record an answer that is not relayed."""

from .. import ops
from ..machine import Refused
from ..verbkit import run

ANSWER_MAX = 4000    # characters in a relayed answer


def _relay(c, a):
    if not a.words.strip():
        raise Refused("the answer is empty")
    if len(a.words) > ANSWER_MAX:
        raise Refused(f"the answer is {len(a.words)} characters; the limit is {ANSWER_MAX}")

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {a.id} does not exist")
        return [ops._ev(c, "question.answered", {"n": a.n, "answer": a.words, "relayed": True})]
    ops._transact(c, a.id, build)
    print(f"{a.id}: answer to question {a.n} recorded as relayed by the manager. A relayed "
          "answer is not proof that the human answered.")


def register(subparsers):
    p = subparsers.add_parser(
        "answer", help="question.answered, relayed: the manager records the human's words",
        description="Record the human's answer as relayed by the manager. The words are kept "
        "exactly as given. A relayed answer is not proof that the human answered; the human "
        "answers directly with `flowbook human answer`.")
    p.add_argument("id")
    p.add_argument("n", type=int, help="the question number")
    p.add_argument("words", help="the human's words, in one argument, word for word (at most "
                                 f"{ANSWER_MAX} characters)")
    p.set_defaults(func=run(_relay))
