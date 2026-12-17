"""Evidence checks outside the write path. Spec §10 C6 and §4.3: every evidence file's SHA-256
matches its event.

`verify_records(records_path)` is the C6 runner; `invariants.CHECKS["C6"]` (T10) calls it with
the records folder. Paths in `evidence.added` are relative to `tasks/<id>/` (the evidence path
base): `evidence/<stage>-<attempt>/<name>`, or a bare name for an `"at": "task"` output.
"""

import hashlib
import os
from pathlib import Path

from .config import Problem
from .records import RecordError, Records


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def latest_evidence(events_path):
    """Path -> sha256 of the latest `evidence.added` for it. A task-root output can be recorded
    again by a later attempt; only the latest event describes the file on disk. The record is
    read as the writer reads it (`Records.parse`): a torn tail or an incomplete last batch is not
    part of it. A damaged record gives nothing here: C1 reports it."""
    try:
        evs, _ = Records.parse(Path(events_path).read_bytes())
    except RecordError:
        return {}
    out = {}
    for ev in evs:
        if ev.get("type") == "evidence.added":
            d = ev.get("data") or {}
            if isinstance(d.get("path"), str):
                out[d["path"]] = d.get("sha256")
    return out


def verify_task(task_dir):
    task_dir = Path(task_dir)
    real = os.path.realpath(task_dir)
    problems = []
    for rel, sha in sorted(latest_evidence(task_dir / "events.jsonl").items()):
        where = f"{task_dir.name}:{rel}"
        p = task_dir / rel
        if os.path.isabs(rel) or not os.path.realpath(p).startswith(real + os.sep):
            problems.append(Problem("C6.bad_path", where,
                                    "evidence path is outside the task folder"))
        elif not p.is_file():
            problems.append(Problem("C6.missing", where, "evidence file is missing"))
        elif _sha(p) != sha:
            problems.append(Problem("C6.mismatch", where,
                                    "evidence file content does not match its event's SHA-256"))
    return problems


def verify_records(records_path):
    """C6 for every task in the records folder. Returns a list of `config.Problem`."""
    tasks = Path(records_path) / "tasks"
    if not tasks.is_dir():
        return []
    problems = []
    for events in sorted(tasks.glob("*/events.jsonl")):
        if events.is_file():        # anything else in its place: C2 reports it
            problems += verify_task(events.parent)
    return problems
