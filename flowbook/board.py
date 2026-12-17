"""Render `board.md` from the records alone (spec §9.2, §9.3).

`render` is pure: it reads the folded state and the pinned config snapshot of each task, and
nothing else (no clock, no environment, no live config). The same records give the same bytes.
`load` reads the records without writing. It takes the task ids from the disk and from the last
records commit, so a deleted task stays on the board as `missing`; `write` puts the result in place atomically.
"""

import os
from collections import namedtuple

from . import machine as M
from . import records as R
from .taskmd import _cell

HEADER = "<!-- rendered by flowbook from events.jsonl; do not edit -->"
SECTIONS = ("Waiting on you", "Active", "Shipped", "Closed")
COLUMNS = ("ID", "Title", "Flow", "State", "Stage", "Level", "Pending gate", "Worker", "Round",
           "Last event time")
WAITING, ACTIVE, SHIPPED, CLOSED = range(4)

# One task on the board. `st` is None when the record cannot be read; `error` then says why, and
# `missing` is True when the log is gone from disk.
Entry = namedtuple("Entry", "task st cfg cancel_open error missing", defaults=(None, False))


def cancel_open(evs):
    """A cancel request waits on the human until the task closes or is reopened after it."""
    last = {}
    for i, ev in enumerate(evs):
        last[ev.get("type")] = i
    return last.get("cancel.requested", -1) > last.get("task.reopened", -1)


def section_of(e):
    """Each task sits in exactly one section. Closed first, then anything waiting on the human
    (a pending gate, an open question, a draft waiting for approval, a cancel request), then
    shipped, then the rest (ready, running, blocked)."""
    st = e.st
    if st is None:
        return ACTIVE
    if st["state"] == "closed":
        return CLOSED
    if st["pending"] or e.cancel_open \
            or any(not q["answered"] for q in st["questions"].values()) \
            or any(o["state"] == "drafted" for o in st["outbox"].values()):
        return WAITING
    if st["state"] == "shipped":
        return SHIPPED
    return ACTIVE


def _row(e):
    st = e.st
    if st is None:
        cells = [e.task, "-", "-", "missing" if e.missing else "unreadable",
                 "-", "-", "-", "-", "-", "-"]
        return "| " + " | ".join(_cell(c) for c in cells) + " |"
    flow = M.flow_def(e.cfg, st["flow"])
    gates = M.gates_of(flow)
    cur = st["cursor_stage"]
    stage = f"{M.stage_ids(flow).index(cur) + 1} {cur}" if cur else "at end"
    if st["running"]:
        stage += f" · attempt {st['running']['attempt']}"
    state = st["state"] + (f" ({st['resolution']})" if st["state"] == "closed" else "")
    pending = ", ".join(gates[g].get("label", g) if g in gates else g for g in sorted(st["pending"]))
    last = (st["last"] or {}).get("ts")
    cells = [e.task, st["title"], st["flow"], state, stage, st["level"] or "none",
             pending or "-", st["worker"] or "-", st["round"], last or "-"]
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def render(entries):
    """The board as Markdown. The order of `entries` does not matter."""
    groups = [[] for _ in SECTIONS]
    for e in entries:
        groups[section_of(e)].append(e)
    for g in groups[:CLOSED]:
        g.sort(key=lambda e: e.task)
    # Closed: newest closing event first, then task id. Two stable sorts give that order.
    groups[CLOSED].sort(key=lambda e: e.task)
    groups[CLOSED].sort(key=lambda e: e.st["closed_ts"] or "", reverse=True)
    out = [HEADER, "", "# Board"]
    for title, group in zip(SECTIONS, groups):
        out += ["", f"## {title}", ""]
        if not group:
            out.append("-")
            continue
        out.append("| " + " | ".join(COLUMNS) + " |")
        out.append("|" + "---|" * len(COLUMNS))
        out += [_row(e) for e in group]
    return "\n".join(out) + "\n"


def task_ids(records):
    """The tasks on disk, and those of the last commit: a deleted task must not leave the board."""
    d = os.path.join(records.path, "tasks")
    disk = os.listdir(d) if os.path.isdir(d) else []
    return sorted({*(t for t in disk if os.path.isfile(records.events_path(t))),
                   *records.tasks_in_head()})


def entry(records, task):
    """Read one task (read only; a torn tail is ignored) and fold it with its pinned snapshot."""
    try:
        evs = records.read(task)
        if not evs:
            return None
        st = M.fold(evs, records.load_snapshot)
        return Entry(task, st, records.load_snapshot(st["config_version"]), cancel_open(evs))
    except (R.RecordError, M.Refused, ValueError) as e:
        return Entry(task, None, None, False, str(e),
                     not os.path.lexists(records.events_path(task)))


def load(records):
    return [e for e in (entry(records, t) for t in task_ids(records)) if e is not None]


def render_records(records):
    return render(load(records))


def path(records):
    return os.path.join(records.path, "board.md")


def write(records):
    """Write board.md atomically (§2.3 step 7). Writes no event and does not commit."""
    content = render_records(records).encode("utf-8")
    records.write_atomic(path(records), content)
    return content
