"""The records folder and the one-writer protocol (spec §2.1, §2.3)."""

import contextlib
import errno
import fcntl
import json
import os
import re
import subprocess
import time
from types import SimpleNamespace

from . import events as E

GITIGNORE = (".lock", "*.flowbook-tmp", "usage/")
TMP_SUFFIX = ".flowbook-tmp"
CORE_DATA_RULES = (
    {"name": "private-key", "pattern": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"},
    {"name": "credential", "pattern": r"(?i)\b(password|passwd|secret|token)\s*[=:]\s*\S{8,}"},
)


class RecordError(RuntimeError):
    """The record cannot be used as it is (broken chain, unknown type or v). Never auto-repaired."""


class LockTimeout(RecordError):
    pass


def settings(cfg, root):
    """records.path, staging, remote and lock_timeout_s from the config (§6.5)."""
    r = cfg.get("records") or {}
    path = r.get("path", ".flowbook/records")
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return SimpleNamespace(path=os.path.normpath(path), staging=r.get("staging", ".flowbook/staging"),
                           remote=r.get("remote"), lock_timeout_s=r.get("lock_timeout_s", 10))


# Test-only fault points. Set from code by the kill tests' child script: (point, marker path).
# The shipped CLI never sets it and reads no environment variable for it.
FAULT = None


def fault(point):
    """Stop here and wait to be killed, when a test set this point."""
    if not FAULT or FAULT[0] != point:
        return
    with open(FAULT[1], "w") as f:
        f.write(point)
    while True:
        time.sleep(60)


def _fsync_dir(d):
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def scan(cfg, items):
    """Data-rules scan (§2.3 step 5). `items` are (label, text). Raises on a hit."""
    from .machine import Refused
    rules = list(CORE_DATA_RULES) + list(cfg.get("data_rules") or [])
    for label, text in items:
        for rule in rules:
            if re.search(rule["pattern"], text):
                raise Refused(f"data rule {rule['name']!r} matched in {label}; nothing written")


def git_env():
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    return env


class Records:
    def __init__(self, s):
        self.s = s
        self.path = s.path
        self._snap = {}
        self.held = []      # events files of faulty tasks, left out of the commit (§2.3 step 2)

    # -------------------------------------------------- layout
    def task_dir(self, task):
        return os.path.join(self.path, "tasks", task)

    def events_path(self, task):
        return os.path.join(self.task_dir(task), "events.jsonl")

    def _git(self, *args, check=False):
        return subprocess.run(["git", "-C", self.path, "-c", "user.name=flowbook",
                               "-c", "user.email=flowbook@localhost", "-c", "commit.gpgsign=false",
                               *args], capture_output=True, text=True, env=git_env(), check=check)

    def ensure_repo(self):
        """Make the records folder its own git repo with its .gitignore. Idempotent: works
        whether or not `init` (T05) made it first. Call it under the lock."""
        os.makedirs(self.path, exist_ok=True)
        if not os.path.exists(os.path.join(self.path, ".git")):
            self._git("init", "-q", check=True)
        gi = os.path.join(self.path, ".gitignore")
        have = []
        if os.path.exists(gi):
            with open(gi) as f:
                have = f.read().split()
        missing = [x for x in GITIGNORE if x not in have]
        if missing:
            with open(gi, "a") as f:
                if have:
                    f.write("\n")
                f.write("".join(x + "\n" for x in missing))

    # -------------------------------------------------- lock (§2.3 step 1)
    @contextlib.contextmanager
    def lock(self):
        os.makedirs(self.path, exist_ok=True)
        fd = os.open(os.path.join(self.path, ".lock"), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            deadline = time.monotonic() + float(self.s.lock_timeout_s)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as e:
                    if e.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        raise
                    if time.monotonic() >= deadline:
                        raise LockTimeout(f"records lock busy for {self.s.lock_timeout_s}s; "
                                          "nothing written")
                    time.sleep(0.02)
            yield
        finally:
            os.close(fd)  # closing the descriptor releases the flock

    # -------------------------------------------------- read and repair (§2.3 step 2)
    @staticmethod
    def parse(raw):
        """Split raw bytes into events and the byte length of the good part (§2.3 step 2).

        Only the end may be dropped: a last piece with no newline, a last complete line that does
        not parse, then an incomplete batch. Damage anywhere else (a bad or non-canonical line
        before the last, a raw carriage return) raises RecordError naming the seq."""
        pieces = raw.split(b"\n")
        lines, tail = pieces[:-1], pieces[-1]
        evs, ends, pos = [], [], 0
        for i, piece in enumerate(lines):
            pos += len(piece) + 1
            last = i == len(lines) - 1 and not tail
            try:
                ev = json.loads(piece)
                ok = isinstance(ev, dict) and E.line(ev) == piece + b"\n"
            except ValueError:
                ev, ok = None, False
            if not ok:
                if last and ev is None:
                    break                       # a complete last line that does not parse
                raise RecordError(f"seq {i + 1}: line is damaged or not in canonical form; "
                                  "not repaired")
            evs.append(ev)
            ends.append(pos)
        good_end = ends[-1] if evs else 0
        while evs:                              # an incomplete batch at the end goes whole
            b = evs[-1].get("batch")
            if not isinstance(b, dict):
                break
            first, n = b.get("first"), b.get("n")
            start = next((i for i, e in enumerate(evs) if e.get("seq") == first), None)
            if start is None or len(evs) - start >= n:
                break
            evs = evs[:start]
            good_end = ends[start - 1] if start > 0 else 0
        return evs, good_end

    def committed(self, task, rev="HEAD"):
        """The events file as committed at `rev`, or b"" if it is not there."""
        proc = subprocess.run(["git", "-C", self.path, "show", f"{rev}:tasks/{task}/events.jsonl"],
                              capture_output=True, env=git_env())
        return proc.stdout if proc.returncode == 0 else b""

    def _check_committed(self, task, raw, keep):
        """S1: the committed file must be a prefix of the disk file, and repair never cuts it."""
        head = self.committed(task)
        if not raw.startswith(head):
            raise RecordError(f"task {task}: events.jsonl differs from the committed record "
                              "(lines removed or changed); not repaired")
        if keep < len(head):
            raise RecordError(f"task {task}: repair would cut committed events; not repaired")

    def uncommitted(self):
        """Tasks whose events.jsonl is not as in HEAD: the only ones `git add -A` could commit a
        half line from. A writer commits last, so one that died is in this list (§2.3 step 2).
        One git call that compares file metadata; no log is read. Without an answer: every task."""
        out = None
        if os.path.exists(os.path.join(self.path, ".git")):
            out = self._git("--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
                            "--untracked-files=all", "--", ":(glob)tasks/*/events.jsonl")
        if out is None or out.returncode != 0:
            d = os.path.join(self.path, "tasks")
            names = os.listdir(d) if os.path.isdir(d) else []
        else:
            names = [entry[3:].split("/")[1] for entry in out.stdout.split("\0") if entry]
        return sorted(t for t in names if os.path.isfile(self.events_path(t)))

    def tail_state(self, task):
        """For `wf check`: "repairable" when the next write drops a torn tail or a half batch of
        this task, "committed" when that tail is already in the git history, else None."""
        with open(self.events_path(task), "rb") as f:
            raw = f.read()
        try:
            evs, keep = self.parse(raw)
            self.verify(task, evs)
        except RecordError:
            return None
        head = self.committed(task)
        if keep == len(raw) or not raw.startswith(head):
            return None
        return "repairable" if keep >= len(head) else "committed"

    def history_check(self, task):
        """C2 (§10): every committed version of events.jsonl must be a prefix of the file on
        disk. Returns a list of problems; empty when the record is consistent."""
        p = self.events_path(task)
        disk = open(p, "rb").read() if os.path.exists(p) else b""
        log = subprocess.run(["git", "-C", self.path, "log", "--format=%H", "--",
                              f"tasks/{task}/events.jsonl"], capture_output=True, text=True,
                             env=git_env())
        problems = []
        for rev in log.stdout.split():
            if not disk.startswith(self.committed(task, rev)):
                problems.append(f"task {task}: commit {rev[:12]} holds events that differ from "
                                "the file on disk")
        return problems

    def read(self, task):
        """Read-only view: complete events, a torn tail ignored. Never writes."""
        p = self.events_path(task)
        if not os.path.exists(p):
            return []
        with open(p, "rb") as f:
            raw = f.read()
        evs, keep = self.parse(raw)
        self.verify(task, evs)
        self._check_committed(task, raw, keep)
        return evs

    def verify(self, task, evs):
        bad = E.verify_chain(evs)
        if bad is not None:
            raise RecordError(f"task {task}: hash chain broken at seq {bad}; not repaired")
        for ev in evs:
            try:
                E.check_envelope(ev)
            except E.EnvelopeError as e:
                raise RecordError(f"task {task}: {e}") from None

    def clear_leftovers(self):
        """Under the lock: remove what a killed writer left behind (temp files, index.lock)."""
        for dirpath, dirnames, files in os.walk(self.path):
            if ".git" in dirnames:
                dirnames.remove(".git")
            for name in files:
                if name.endswith(TMP_SUFFIX):
                    os.remove(os.path.join(dirpath, name))
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(self.path, ".git", "index.lock"))

    def load_and_repair(self, task, ts):
        """Under the lock: clear leftovers, then repair and load the task being written."""
        self.clear_leftovers()
        return self.repair(task, ts)

    def repair(self, task, ts):
        """Under the lock: drop a torn tail or incomplete batch of one task, verify. Returns
        (events, True if something was dropped)."""
        p = self.events_path(task)
        if not os.path.exists(p):
            return [], False
        with open(p, "rb") as f:
            raw = f.read()
        evs, keep = self.parse(raw)
        self.verify(task, evs)
        self._check_committed(task, raw, keep)
        if keep == len(raw):
            return evs, False
        content = raw[:keep]
        if evs:     # truncate and record.repaired in one atomic replace (M2)
            body = {"v": E.VERSION, "seq": len(evs) + 1, "ts": ts, "task": task,
                    "type": "record.repaired", "actor": dict(E.CLI_ACTOR), "channel": "agent",
                    "data": {"truncated_bytes": len(raw) - keep,
                             "reason": "torn tail or incomplete batch"}}
            rep = E.seal(body, evs[-1]["hash"])
            content += E.line(rep)
            evs = evs + [rep]
        self.write_atomic(p, content, point="repairing")
        return evs, True

    # -------------------------------------------------- append (§2.3 step 6)
    def append(self, task, sealed):
        os.makedirs(self.task_dir(task), exist_ok=True)
        data = b"".join(E.line(ev) for ev in sealed)
        new = not os.path.exists(self.events_path(task))
        fd = os.open(self.events_path(task), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            if FAULT and FAULT[0] == "torn":
                os.write(fd, data[:len(data) // 2])
                os.fsync(fd)
                fault("torn")
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        if new:
            _fsync_dir(self.task_dir(task))
        fault("appended")

    # -------------------------------------------------- render (§2.3 step 7)
    def write_atomic(self, path, content, point=None):
        d, name = os.path.split(path)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, f".{name}{TMP_SUFFIX}")
        with open(tmp, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if point:
            fault(point)
        os.replace(tmp, path)
        _fsync_dir(d)

    # -------------------------------------------------- commit (§2.3 step 8)
    def commit(self, message):
        """Commit everything but the events files in `held`. A failure does not undo the append;
        the next write commits."""
        add = self._git("add", "-A", "--", ".", *(f":(exclude,literal){p}" for p in self.held))
        fault("committing")
        if add.returncode != 0:
            return False
        if not self._git("status", "--porcelain").stdout.strip():
            return True
        return self._git("commit", "-q", "-m", message).returncode == 0

    # -------------------------------------------------- config snapshots (§2.1)
    def snapshot_path(self, version):
        return os.path.join(self.path, "config", f"{version}.json")

    def write_snapshot(self, version, cfg):
        p = self.snapshot_path(version)
        if not os.path.exists(p):
            self.write_atomic(p, E.canonical(cfg) + b"\n")

    def load_snapshot(self, version):
        if version not in self._snap:
            try:
                with open(self.snapshot_path(version), "rb") as f:
                    self._snap[version] = json.loads(f.read())
            except FileNotFoundError:
                raise RecordError(f"config snapshot {version} is missing") from None
        return self._snap[version]
