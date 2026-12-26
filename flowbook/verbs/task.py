"""`flowbook task`: new, show, status, ship, round, close, cancel (spec §11.2)."""

import json

from .. import machine, ops, taskmd
from ..verbkit import kv, run


def _new(c, a):
    level = None
    if a.level:
        level = {"proposed": a.level_proposed or a.level, "chosen": a.level,
                 "reason": a.level_reason or ""}
    links = [dict(zip(("kind", "ref"), x.split("=", 1))) for x in a.link]
    evs = ops.task_new(c, a.id, title=a.title, flow=a.flow, goal=a.goal, criteria=a.criteria,
                       output=a.output, repos=[kv(r) for r in a.repo], level=level, links=links,
                       worker=a.worker, session=a.session, parent=a.parent, follows=a.follows)
    print(f"{a.id}: created (seq {evs[-1]['seq']})")


def _show(c, a):
    st = ops.load(c, a.id)
    if not st["exists"]:
        raise ops.Refused(f"task {a.id} does not exist")
    print(taskmd.render(st, c.records.load_snapshot(st["config_version"])), end="")


def _read_only(c, st):
    """True while the worker may not change the worktree (hook H3, decision M2-21): the `read_only`
    value of the running stage, else of the stage at the cursor; at the end of the flow, true when
    every stage is read only."""
    flow = machine.flow_def(c.records.load_snapshot(st["config_version"]), st["flow"])
    sid = st["running"]["stage"] if st["running"] else st["cursor_stage"]
    stages = flow["stages"] if sid is None else [machine.stage_def(flow, sid)]
    return all(s.get("read_only") is True for s in stages)


def _status(c, a):
    st = ops.load(c, a.id)
    if not st["exists"]:
        raise ops.Refused(f"task {a.id} does not exist")
    view = {"task": a.id, "state": st["state"], "resolution": st["resolution"],
            "cursor": st["cursor_stage"], "round": st["round"], "level": st["level"],
            "pending_gates": sorted(st["pending"]),
            "running": st["running"] and {k: st["running"][k] for k in ("stage", "attempt")},
            "read_only": _read_only(c, st)}
    if a.json:
        print(json.dumps(view, sort_keys=True))
    else:
        print(f"{a.id}: {view['state']} · cursor {view['cursor'] or 'at end'} · "
              f"round {view['round']} · gates pending: {', '.join(view['pending_gates']) or '-'}")


def _ship(c, a):
    ops.task_ship(c, a.id, links=[dict(zip(("kind", "ref"), x.split("=", 1))) for x in a.link])
    print(f"{a.id}: shipped")


def _round(c, a):
    ops.round_start(c, a.id, reason=a.reason, source=a.source, entry=a.entry,
                    repos=[kv(r) for r in a.repo] or None)
    print(f"{a.id}: new round started")


def _close(c, a):
    ops.task_close(c, a.id, reason=a.reason)
    print(f"{a.id}: closed (done)")


def _cancel(c, a):
    ops.cancel_request(c, a.id, reason=a.reason)
    print(f"{a.id}: cancel requested; only the human can cancel")


def register(subparsers):
    p = subparsers.add_parser("task", help="create and move tasks")
    sub = p.add_subparsers(dest="task_cmd", required=True)

    n = sub.add_parser("new", help="create a task (task.created)")
    n.add_argument("id")
    n.add_argument("--title", required=True)
    n.add_argument("--flow", required=True)
    n.add_argument("--goal", required=True)
    n.add_argument("--criteria", action="append", default=[])
    n.add_argument("--output", required=True)
    n.add_argument("--level")
    n.add_argument("--level-proposed")
    n.add_argument("--level-reason")
    n.add_argument("--repo", action="append", required=True,
                   help="id=..,path=..,worktree=..,branch=..,target=..,base=.. (home first)")
    n.add_argument("--link", action="append", default=[], help="kind=ref")
    n.add_argument("--worker")
    n.add_argument("--session", default="continue", choices=("continue", "fresh"))
    n.add_argument("--parent")
    n.add_argument("--follows")
    n.set_defaults(func=run(_new))

    for name, fn, help_ in (("show", _show, "print the rendered task.md"),
                            ("status", _status, "state, cursor and pending gates")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("id")
        if name == "status":
            s.add_argument("--json", action="store_true")
        s.set_defaults(func=run(fn, need_actor=False))

    s = sub.add_parser("ship", help="task.shipped")
    s.add_argument("id")
    s.add_argument("--link", action="append", default=[])
    s.set_defaults(func=run(_ship))

    r = sub.add_parser("round", help="round.started (a follow-up round)")
    r.add_argument("id")
    r.add_argument("--reason", required=True)
    r.add_argument("--source", required=True)
    r.add_argument("--entry")
    r.add_argument("--repo", action="append", default=[],
                   help="the full new list, fields as in `task new` (default: no change)")
    r.set_defaults(func=run(_round))

    c = sub.add_parser("close", help="task.closed done")
    c.add_argument("id")
    c.add_argument("--reason", required=True)
    c.set_defaults(func=run(_close))

    x = sub.add_parser("cancel", help="cancel.requested (only the human cancels)")
    x.add_argument("id")
    x.add_argument("--reason", required=True)
    x.set_defaults(func=run(_cancel))
