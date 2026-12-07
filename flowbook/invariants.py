"""The invariants `wf check` runs (spec section 10), and where the old S1 to S8 checks went.

`CHECKS` lists C1 to C12. Each entry has a runner, or names the task it waits for. `S_CHECKS` maps
each check of the older static file check onto a C check, or onto the static workflow eval (T23).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from flowbook import config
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
    with path.open("r", encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for n, line in enumerate(lines, start=1):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError as exc:
            return problems + [Problem("C1.chain", where, f"line {n} is not JSON: {exc}")]
        seq = ev.get("seq")
        if seq != n or ev.get("prev") != prev or ev.get("hash") != event_hash(ev):
            return problems + [Problem("C1.chain", where, f"chain breaks at seq {seq if seq is not None else n} (line {n})")]
        if ev.get("v") not in ENVELOPE_VERSIONS:
            problems.append(Problem("C1.unknown_version", where, f"seq {n}: unknown v {ev.get('v')!r}", "warning"))
        if ev.get("type") not in EVENT_TYPES:
            problems.append(Problem("C1.unknown_type", where, f"seq {n}: unknown type {ev.get('type')!r}", "warning"))
        prev = ev["hash"]
    return problems


def check_c1(project, cfg):
    problems = []
    for events in _event_files(project, cfg):
        problems += verify_chain(events, str(events.parent.name))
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
    out = _git(records, "status", "--porcelain")
    if out.returncode == 0 and out.stdout.strip():
        return [Problem("C10.uncommitted", str(records), "records have uncommitted changes", "warning")]
    return []


# ---------------------------------------------------------------- C11


def check_c11(project, cfg):
    """Every pinned config version has a snapshot whose hash matches."""
    problems = []
    snapdir = records_dir(Path(project), cfg) / "config"
    pinned = set()
    for events in _event_files(project, cfg):
        for line in events.read_text(encoding="utf-8").splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue  # C1 reports it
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
            actual = hashlib.sha256(canonical(json.loads(snap.read_text(encoding="utf-8")))).hexdigest()
        except json.JSONDecodeError:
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
    "C2": Check("committed events match the file on disk", waits_for="T06 (records history)"),
    "C3": Check("folding events hits no illegal transition", waits_for="T06 (state machine)"),
    "C4": Check("human-only events have channel tty or code", waits_for="T07 (human-only event list)"),
    "C5": Check("task.md and board.md equal a fresh render", waits_for="T06 and T10 (renderers)"),
    "C6": Check("evidence SHA-256 matches its event", waits_for="T08 (evidence path base)"),
    "C7": Check("config rules", check_c7),
    "C8": Check("stage skill paths and pack skills resolve", check_c8),
    "C9": Check("records and staging gitignored; records is its own repo", check_c9),
    "C10": Check("records are committed (warning)", check_c10),
    "C11": Check("pinned config versions have matching snapshots", check_c11),
    "C12": Check("every repos[] base is an ancestor of its target", waits_for="T06 (repos[] in task.created)"),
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
    for cid in ("C1", "C9", "C10", "C11"):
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
    return sorted(tasks.glob("*/events.jsonl")) if tasks.is_dir() else []


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
