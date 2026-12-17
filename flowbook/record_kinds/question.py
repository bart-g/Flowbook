"""`flowbook record question <task> "<text>" --option <o> --option <o> ... --recommend <k>`:
`question.asked` (spec §3.4). A worker or a manager asks; the human answers.

The CLI gives the number `n`: the next free one, chosen under the records lock, so two askers
never get the same number. A question has at least two options, all different and non-empty;
`--recommend` names one by its number (from 1), and `recommendation` holds that option's text.

The human answers with `flowbook human answer <task> <n> <answer>`; a manager who relays the
human's words uses `flowbook record answer`. To wait for the answer, a worker blocks the stage
with `flowbook stage block <task> --reason ... --question <n>`."""

from .. import ops
from ..machine import Refused
from ..showtext import show
from ..verbkit import run

TEXT_MAX = 2000      # characters in the question text
OPTION_MAX = 300     # characters in one option
OPTIONS_MAX = 10     # options in one question


def _key(option):
    """Options are compared after trimming and collapsing spaces (review N3)."""
    return " ".join(option.split())


def _check(a):
    if not a.text.strip():
        raise Refused("the question text is empty")
    if len(a.text) > TEXT_MAX:
        raise Refused(f"the question text is {len(a.text)} characters; the limit is {TEXT_MAX}")
    if len(a.option) < 2:
        raise Refused("a question needs at least two options (--option, once for each)")
    if len(a.option) > OPTIONS_MAX:
        raise Refused(f"a question has at most {OPTIONS_MAX} options; {len(a.option)} given")
    for i, o in enumerate(a.option, 1):
        if not o.strip():
            raise Refused(f"an option is empty (option {i})")
        if len(o) > OPTION_MAX:
            raise Refused(f"option {i} is {len(o)} characters; the limit is {OPTION_MAX}")
    if len({_key(o) for o in a.option}) != len(a.option):
        raise Refused("the options must differ from each other (spaces at the ends and runs of "
                      "spaces do not count)")
    if not 1 <= a.recommend <= len(a.option):
        raise Refused(f"--recommend must be an option number from 1 to {len(a.option)}")


def _ask(c, a):
    _check(a)

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {a.id} does not exist")
        n = max([int(k) for k in st["questions"]] or [0]) + 1
        return [ops._ev(c, "question.asked", {"n": n, "text": a.text, "options": list(a.option),
                                              "recommendation": a.option[a.recommend - 1]})]
    ev = next(e for e in ops._transact(c, a.id, build) if e["type"] == "question.asked")
    n = ev["data"]["n"]
    print(f"{a.id}: question {n} recorded (recommended: {a.recommend}. "
          f"{show(ev['data']['recommendation'])})")
    print(f"to wait for the answer: flowbook stage block {a.id} --reason <reason> --question {n}")


def register(subparsers):
    p = subparsers.add_parser("question", help="question.asked: a numbered question with "
                                               "options and one recommended option")
    p.add_argument("id")
    p.add_argument("text", help=f"the question, in one argument (at most {TEXT_MAX} characters)")
    p.add_argument("--option", action="append", default=[], required=True,
                   help=f"one option; give it once for each (2 to {OPTIONS_MAX}, each at most "
                        f"{OPTION_MAX} characters)")
    p.add_argument("--recommend", type=int, required=True, metavar="<k>",
                   help="the number of the recommended option, from 1")
    p.set_defaults(func=run(_ask))
