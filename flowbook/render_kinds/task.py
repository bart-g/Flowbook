"""`flowbook render task <id>`: task.md from the task's events (spec §9.1, `taskmd.render`)."""

import os

from .. import ops, taskmd
from ..verbkit import run


def _text(c, task):
    st = ops.load(c, task)
    if not st["exists"]:
        raise ops.Refused(f"task {task} does not exist")
    return taskmd.render(st, c.records.load_snapshot(st["config_version"]))


def _task(c, a):
    if a.stdout:
        print(_text(c, a.id), end="")
        return 0
    rec = c.records
    with rec.lock():    # read and write under the lock, so a newer write is never undone
        rec.ensure_repo()
        rec.clear_leftovers()
        ops.settle(c)   # §2.3 step 2: this commits every task's files too
        text = _text(c, a.id)
        path = os.path.join(rec.task_dir(a.id), "task.md")
        rec.write_atomic(path, text.encode("utf-8"))
        rec.commit(f"render: {a.id} task.md")
    print(path)
    return 0


def register(subparsers):
    p = subparsers.add_parser("task", help="render one task's task.md from its events")
    p.add_argument("id")
    p.add_argument("--stdout", action="store_true", help="print task.md; write nothing")
    p.set_defaults(func=run(_task, need_actor=False))
