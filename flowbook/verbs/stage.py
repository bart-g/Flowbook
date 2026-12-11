"""`flowbook stage`: start, done, block, unblock, abort (spec §11.2)."""

from .. import brief, ops
from ..verbkit import run


def _start(c, a):
    template = brief.load_template(c.root)   # a bad project template stops before any event
    if a.again:                              # print the brief again: reads only, writes nothing
        print(brief.for_task(c, a.id, template), end="")
        return
    ev = ops.stage_start(c, a.id)
    d = ev["data"]
    print(f"{a.id}: stage {d['stage']} attempt {d['attempt']} round {d['round']} started\n")
    print(brief.for_task(c, a.id, template), end="")


def _done(c, a):
    evs = ops.stage_done(c, a.id)
    gates = [e["data"]["gate"] for e in evs if e["type"] == "gate.requested"]
    print(f"{a.id}: stage done" + (f"; gate requested: {', '.join(gates)}" if gates else ""))


def _block(c, a):
    ops.stage_block(c, a.id, reason=a.reason, questions=a.question)
    print(f"{a.id}: blocked")


def _unblock(c, a):
    ops.stage_unblock(c, a.id, answer_refs=a.answer_ref)
    print(f"{a.id}: running again")


def _abort(c, a):
    ops.attempt_abort(c, a.id, reason=a.reason)
    print(f"{a.id}: attempt aborted; the next start is a new attempt")


def register(subparsers):
    p = subparsers.add_parser("stage", help="run stage attempts")
    sub = p.add_subparsers(dest="stage_cmd", required=True)
    for name, fn, help_ in (("start", _start, "stage.started at the cursor"),
                            ("done", _done, "check the contract, take in staging, stage.done")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("id")
        s.set_defaults(func=run(fn))
        if name == "start":
            s.add_argument("--again", action="store_true",
                           help="print the brief of the running attempt again; writes nothing")
    b = sub.add_parser("block", help="stage.blocked")
    b.add_argument("id")
    b.add_argument("--reason", required=True)
    b.add_argument("--question", action="append", type=int, default=[])
    b.set_defaults(func=run(_block))
    u = sub.add_parser("unblock", help="stage.unblocked")
    u.add_argument("id")
    u.add_argument("--answer-ref", action="append", type=int, default=[])
    u.set_defaults(func=run(_unblock))
    x = sub.add_parser("abort", help="attempt.aborted (a dead or lost attempt)")
    x.add_argument("id")
    x.add_argument("--reason", required=True)
    x.set_defaults(func=run(_abort))
