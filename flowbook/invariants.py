"""The invariants `wf check` runs (spec section 10), and where the old S1 to S8 checks went.

`CHECKS` lists C1 to C13. Each entry has a runner, or names the task it waits for. `S_CHECKS` maps
each check of the older static file check onto a C check, or onto the static workflow eval (T23).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from flowbook import board, config, evidence, humanonly, ops, taskmd
from flowbook import machine as M
from flowbook import records as R
from flowbook.config import Problem

ZERO_HASH = "0" * 64
ENVELOPE_VERSIONS = {1}
# Spec section 3.4. T06 owns the event catalogue; when its module lands, use its list instead.
EVENT_TYPES = frozenset("""
task.created task.assigned task.updated task.repos_changed task.criteria_changed
task.config_migrated stage.started attempt.aborted contract.failed stage.done stage.blocked
stage.unblocked gate.requested gate.answered gate.withdrawn level.raised level.lowered
evidence.added question.asked question.answered note.added correction.added lesson.added
outbox.drafted outbox.approved outbox.posted outbox.withdrawn task.shipped round.started
cancel.requested task.cancelled task.retyped task.closed task.reopened approval.code_issued
approval.code_used score.written record.repaired
""".split())
RECORDS_IGNORE = (".lock", "*.flowbook-tmp", "usage/")


# C1 and C5 after a kill (M1-19): still an error, and the message says that it repairs itself.
REPAIRABLE = "repairable: the next write to any task fixes it"


# ---------------------------------------------------------------- C1


def canonical(obj) -> bytes:
    """Spec 3.2."""
    return config.canonical(obj)


def event_hash(event: dict) -> str:
    """Spec 3.3: SHA-256 of the canonical form of the event without `hash`."""
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


def verify_chain(path: Path, where: str):
    """C1 for one events.jsonl: chain, seq without gaps, known `v` and `type`."""
    problems = []
    prev = ZERO_HASH
    raw = path.read_bytes()
    *lines, tail = raw.split(b"\n")      # spec 3.1: only "\n" ends a line (`str.splitlines` has more)
    for n, line in enumerate(lines, start=1):
        try:
            ev = json.loads(line)
            same = isinstance(ev, dict) and canonical(ev) == line
        except ValueError as exc:
            return problems + [Problem("C1.chain", where, f"line {n} is not JSON: {exc}")]
        if not same:
            return problems + [Problem("C1.chain", where, f"line {n} is not an event in canonical form")]
        seq = ev.get("seq")
        if seq != n or ev.get("prev") != prev or ev.get("hash") != event_hash(ev):
            return problems + [Problem("C1.chain", where, f"chain breaks at seq {seq if seq is not None else n} (line {n})")]
        if ev.get("v") not in ENVELOPE_VERSIONS:
            problems.append(Problem("C1.unknown_version", where, f"seq {n}: unknown v {ev.get('v')!r}", "warning"))
        if ev.get("type") not in EVENT_TYPES:
            problems.append(Problem("C1.unknown_type", where, f"seq {n}: unknown type {ev.get('type')!r}", "warning"))
        prev = ev["hash"]
    if tail:
        try:
            json.loads(tail)
            fault = "has no line end"
        except ValueError as exc:
            fault = f"is not JSON: {exc}"
        problems.append(Problem("C1.chain", where, f"line {len(lines) + 1} {fault}"))
    elif R.Records.parse(raw)[1] != len(raw):
        problems.append(Problem("C1.chain", where, "the last batch is not complete"))
    return problems


def check_c1(project, cfg):
    rec = _records(project, cfg)
    problems = []
    for events in _event_files(project, cfg):
        task = events.parent.name
        found = verify_chain(events, task)
        if any(p.code == "C1.chain" for p in found):
            hint = {"repairable": f" (half-written end; {REPAIRABLE})",
                    "committed": " (half-written end, already committed to the records history; "
                                 "flowbook does not repair it)"}.get(rec.tail_state(task), "")
            found = [Problem(p.code, p.where, p.message + hint, p.severity)
                     if p.code == "C1.chain" else p for p in found]
        problems += found
    return problems


# ---------------------------------------------------------------- C2, C3, C5, C12 (T10)


def _records(project, cfg):
    return R.Records(R.settings(cfg, str(project)))


def _task_ids(project, cfg):
    return [p.parent.name for p in _event_files(project, cfg)]


def check_c2(project, cfg):
    """Every committed version of each events.jsonl is a prefix of the file on disk (T06 S1). The
    tasks come from the history too: a deleted record is not on disk."""
    rec = _records(project, cfg)
    return [Problem("C2.history", f"tasks/{task}", msg)
            for task in sorted({*_task_ids(project, cfg), *rec.tasks_in_history()})
            for msg in rec.history_check(task)]


def _fold(rec, task):
    """(events, state, problem). A record C1 rejects is skipped here: C1 reports it."""
    with open(rec.events_path(task), "rb") as fh:
        raw = fh.read()
    try:
        evs, _ = rec.parse(raw)
        rec.verify(task, evs)
    except R.RecordError:
        return None, None, None
    if not evs:
        return evs, None, None
    try:
        return evs, M.fold(evs, rec.load_snapshot), None
    except M.Refused as exc:
        seq = len(evs)
        st = M.initial(task)    # find the event that was refused, for the message
        try:
            types = M.batch_types(evs)
        except M.Refused as bad:    # a `batch` field that does not match its events (R2-S1)
            return evs, None, Problem("C3.illegal", f"tasks/{task}", str(bad))
        for ev in evs:
            try:
                M.apply(st, ev, rec.load_snapshot, None, types.get(ev.get("seq")))
            except M.Refused:
                seq = ev.get("seq")
                break
        return evs, None, Problem("C3.illegal", f"tasks/{task}", f"seq {seq}: {exc}")
    except R.RecordError as exc:
        return evs, None, Problem("C3.unfoldable", f"tasks/{task}", str(exc))


def check_c3(project, cfg):
    """Folding every task's events with its pinned snapshot hits no illegal transition."""
    rec = _records(project, cfg)
    return [p for p in (_fold(rec, t)[2] for t in _task_ids(project, cfg)) if p]


def check_c5(project, cfg):
    """task.md and board.md equal a fresh render (spec §9.3). Renders in memory; writes nothing."""
    rec = _records(project, cfg)
    problems = []
    behind = None       # tasks the next write settles; asked only when a task.md differs
    for task in _task_ids(project, cfg):
        e = board.entry(rec, task)
        if e is None or e.st is None:
            continue    # C1 or C2 reports why the record cannot be read
        want = taskmd.render(e.st, e.cfg).encode("utf-8")
        path = Path(rec.task_dir(task)) / "task.md"
        if not path.is_file() or path.read_bytes() != want:
            behind = rec.unsettled() if behind is None else behind
            problems.append(Problem("C5.task_md", f"tasks/{task}/task.md",
                                    "differs from a fresh render (edited by hand, or not "
                                    "rendered); run `flowbook render task " + task + "`"
                                    + (f" ({REPAIRABLE})" if task in behind else "")))
    entries = board.load(rec)
    path = Path(board.path(rec))
    if entries or path.exists():
        if not path.is_file() or path.read_bytes() != board.render(entries).encode("utf-8"):
            problems.append(Problem("C5.board", "board.md",
                                    "differs from a fresh render (edited by hand, or not "
                                    "rendered); run `flowbook render board`"
                                    # no hint beside a task that the next write does not fix
                                    + ("" if rec.damaged() else f" ({REPAIRABLE})")))
    return problems


def check_c4(project, cfg):
    """Every human-only event has channel tty or code (§10 C4). The list and the check are
    `flowbook.humanonly` (T07); a record C1 rejects is skipped here."""
    rec = _records(project, cfg)
    problems = []
    for task in _task_ids(project, cfg):
        evs, _, _ = _fold(rec, task)
        for seq, msg in humanonly.c4_problems(evs or []):
            problems.append(Problem("C4.human_channel", f"tasks/{task}", f"seq {seq}: {msg}"))
    return problems


def check_c12(project, cfg):
    """Every `base` in a task's repos[] is an ancestor of its `target` (§4.4)."""
    rec = _records(project, cfg)
    problems = []
    for task in _task_ids(project, cfg):
        _, st, _ = _fold(rec, task)
        for repo in (st or {}).get("repos") or []:
            where = f"tasks/{task} repo {repo.get('id')}"
            if not Path(repo.get("path") or "").is_dir():
                problems.append(Problem("C12.repo_missing", where,
                                        f"repo path {repo.get('path')} is missing; base not checked",
                                        "warning"))
            elif not ops._base_ok(repo):
                problems.append(Problem("C12.base", where, f"base {repo.get('base')} is not an "
                                        f"ancestor of {repo.get('target')}"))
    return problems


def check_c6(project, cfg):
    """Every evidence file's SHA-256 matches its event. `flowbook.evidence` does the work (T08)."""
    return evidence.verify_records(records_dir(project, cfg))


def check_c13(project, cfg):
    """A notice, not an error: an open task has a level, the live config has none (M1-15)."""
    if M.level_names(cfg) is not None:
        return []
    rec = _records(project, cfg)
    problems = []
    for task in _task_ids(project, cfg):
        _, st, _ = _fold(rec, task)
        if st is None or st["state"] == "closed" or st["level"] is None:
            continue
        problems.append(Problem("C13.level_without_levels", f"tasks/{task}",
                                f"the task has level {st['level']}, but the live config has no "
                                "levels; a human can migrate it (this removes the level), or "
                                "cancel or supersede it", "notice"))
    return problems


# ---------------------------------------------------------------- C7, C8


def check_c7(project, cfg):
    """Config rules. `flowbook.config` does the work; `run_all` gets them from validate_project."""
    _, problems = config.validate_project(project)
    return [p for p in problems if not p.code.startswith(("skill.", "pack."))]


def check_c8(project, cfg):
    return config.check_skills(project, cfg)


# ---------------------------------------------------------------- C9, C10


def check_c9(project, cfg):
    project = Path(project)
    problems = []
    records = records_dir(project, cfg)
    staging = _resolve(project, _records_key(cfg, "staging"))
    for name, folder in (("records", records), ("staging", staging)):
        if _git(project, "check-ignore", "-q", "--no-index", str(folder) + "/").returncode != 0:
            problems.append(Problem("C9.not_ignored", str(folder),
                                    f"the {name} folder is not gitignored by the home repo"))
    if not records.is_dir():
        problems.append(Problem("C9.records_missing", str(records), "records folder does not exist; run `flowbook init --write`"))
        return problems
    if not (records / ".git").exists():
        problems.append(Problem("C9.records_not_repo", str(records), "records folder is not its own git repo"))
    ignore = records / ".gitignore"
    lines = ignore.read_text(encoding="utf-8").split() if ignore.is_file() else []
    missing = [e for e in RECORDS_IGNORE if e not in lines]
    if missing:
        problems.append(Problem("C9.records_gitignore", str(ignore), f"must list {', '.join(missing)}"))
    return problems


def check_c10(project, cfg):
    records = records_dir(Path(project), cfg)
    if not (records / ".git").exists():
        return []
    rec = _records(project, cfg)
    problems = [Problem("C10.layout", str(records), f"the records repo cannot make a true commit: {msg}")
                for msg in rec.layout_faults()]
    out = rec._git("status", "--porcelain")
    if out.returncode == 0 and out.stdout.strip():
        problems.append(Problem("C10.uncommitted", str(records), "records have uncommitted changes", "warning"))
    problems += _head_vs_disk(rec, project, cfg)
    hidden = rec.ignored()
    if hidden:
        problems.append(Problem("C10.ignored", str(records),
                                "git ignores " + ", ".join(hidden[:5])
                                + (f" and {len(hidden) - 5} more" if len(hidden) > 5 else "")
                                + "; the next write commits it anyway", "warning"))
    return problems


def _head_vs_disk(rec, project, cfg):
    """Each task's log in HEAD, read with plumbing, against the disk: the disk is HEAD, or HEAD
    plus lines not committed yet (a warning; the next write commits them). Anything else is an
    error. This does not trust `git status`, which a filter or a flag can fool."""
    head = rec.head_entries()
    problems = []
    for task in _task_ids(project, cfg):
        path = f"tasks/{task}/events.jsonl"
        _, oid = head.get(path, ("", ""))
        try:
            disk = rec.raw(task) or b""
        except R.RecordError:
            continue        # C2 reports it
        if oid and R._blob_id(disk, len(oid)) == oid:
            continue
        committed = rec.committed(task) if oid else b""
        if not disk.startswith(committed):
            problems.append(Problem("C10.head", path, "differs from the last records commit, and "
                                    "not only by new lines at the end"))
            continue
        rest = disk[len(committed):]
        n = rest.count(b"\n") + (0 if rest.endswith(b"\n") else 1)
        problems.append(Problem("C10.uncommitted", path, f"{n} event line(s) are not in the records "
                                "history yet; the next write commits them", "warning"))
    return problems


# ---------------------------------------------------------------- C11


def check_c11(project, cfg):
    """Every pinned config version has a snapshot whose hash matches."""
    problems = []
    snapdir = records_dir(Path(project), cfg) / "config"
    pinned = set()
    for events in _event_files(project, cfg):
        for line in events.read_bytes().split(b"\n"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue  # C1 reports it
            if not isinstance(ev, dict):
                continue
            data = ev.get("data") or {}
            if ev.get("type") == "task.created" and "config_version" in data:
                pinned.add(data["config_version"])
            elif ev.get("type") == "task.config_migrated" and "to" in data:
                pinned.add(data["to"])
    for version in sorted(pinned):
        snap = snapdir / f"{version}.json"
        if not snap.is_file():
            problems.append(Problem("C11.missing", str(snap), f"no snapshot for config version {version}"))
            continue
        try:
            actual = hashlib.sha256(canonical(json.loads(snap.read_bytes()))).hexdigest()
        except (ValueError, OSError):       # not JSON, not text, or not readable
            actual = None
        if actual != version:
            problems.append(Problem("C11.mismatch", str(snap), "snapshot does not hash to its version"))
    return problems


# ---------------------------------------------------------------- tables


@dataclass(frozen=True)
class Check:
    text: str
    run: Optional[Callable] = None
    waits_for: str = ""


CHECKS = {
    "C1": Check("events.jsonl chains verify; seq has no gaps; v and type known", check_c1),
    "C2": Check("committed events match the file on disk", check_c2),
    "C3": Check("folding events hits no illegal transition", check_c3),
    "C4": Check("human-only events have channel tty or code", check_c4),
    "C5": Check("task.md and board.md equal a fresh render", check_c5),
    "C6": Check("evidence SHA-256 matches its event", check_c6),
    "C7": Check("config rules", check_c7),
    "C8": Check("stage skill paths and pack skills resolve", check_c8),
    "C9": Check("records and staging gitignored; records is its own repo", check_c9),
    "C10": Check("records are committed (warning)", check_c10),
    "C11": Check("pinned config versions have matching snapshots", check_c11),
    "C12": Check("every repos[] base is an ancestor of its target", check_c12),
    "C13": Check("no open task has a level while the config has no levels (notice)", check_c13),
}


@dataclass(frozen=True)
class OldCheck:
    name: str
    maps_to: str  # a C check, or "T23" for the static workflow eval
    reason: str


S_CHECKS = {
    "S1": OldCheck("paths", "C8", "skill paths in config must resolve; paths quoted inside skill text are T23"),
    "S2": OldCheck("references", "T23", "compares a docs index with a folder: prose, not config"),
    "S3": OldCheck("gates", "C7", "gate `after` names a stage; level gate names are declared; rounds.entry names a stage"),
    "S4": OldCheck("template", "T23", "brief fields against the brief template and worker skill (after T11, T12)"),
    "S5": OldCheck("invariants", "T23", "a rule dropped from a skill text: prose"),
    "S6": OldCheck("contradictions", "T23", "a phrase in a skill that allows what a rule forbids: prose"),
    "S7": OldCheck("front matter", "T23", "skill header fields; the spec defines no stage skill header"),
    "S8": OldCheck("size", "T23", "size against a baseline; T23 owns word ceilings and line budgets"),
}


def run_all(project):
    """Run every built check. Return (problems, list of (check id, waits_for) not run)."""
    project = Path(project)
    cfg, problems = config.validate_project(project)
    skipped = [(cid, c.waits_for) for cid, c in CHECKS.items() if c.run is None]
    if cfg is None or any(p.severity == "error" for p in problems):
        return problems, skipped  # C7 and C8 already ran inside validate_project
    for cid in ("C1", "C2", "C3", "C4", "C5", "C6", "C9", "C10", "C11", "C12", "C13"):
        problems += CHECKS[cid].run(project, cfg)
    return problems, skipped


# ---------------------------------------------------------------- helpers


def _records_key(cfg, key):
    return (cfg.get("records") or {}).get(key, config.DEFAULTS["records"][key])


def _resolve(project: Path, path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else project / p


def records_dir(project: Path, cfg) -> Path:
    return _resolve(Path(project), _records_key(cfg, "path"))


def _event_files(project, cfg):
    tasks = records_dir(Path(project), cfg) / "tasks"
    return sorted(p for p in tasks.glob("*/events.jsonl") if p.is_file()) if tasks.is_dir() else []


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
