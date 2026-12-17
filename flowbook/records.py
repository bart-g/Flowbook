"""The records folder and the one-writer protocol (spec §2.1, §2.3)."""

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from types import SimpleNamespace

from . import events as E

GITIGNORE = (".lock", "*.flowbook-tmp", "usage/")
TMP_SUFFIX = ".flowbook-tmp"
LOGS = ":(glob)tasks/*/events.jsonl"     # git pathspec of every task's log
CORE_DATA_RULES = (
    {"name": "private-key", "pattern": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"},
    {"name": "credential", "pattern": r"(?i)\b(password|passwd|secret|token)\s*[=:]\s*\S{8,}"},
)


class RecordError(RuntimeError):
    """The record cannot be used as it is (broken chain, unknown type or v). Never auto-repaired."""


class LockTimeout(RecordError):
    pass


class NotCommitted(RecordError):
    """Files on disk are kept, but the records commit did not happen or does not hold them."""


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
    """For git calls in the project's own repos: the caller's repo variables removed."""
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    return env


def records_env():
    """For git calls in the records repo: no GIT_* variable of the caller (object folder, config,
    index, work tree ...), and `git replace` objects off, so they cannot fake the history."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


# Settings that would make git skip, hide or change records files, switched off for every call:
# hooks (they run on commit), sparse checkout, stat shortcuts, line-end and attribute rewrites.
# A rule inside the records repo (.gitattributes, info/attributes) is caught by `_staged_fault`.
GIT_SETTINGS = ("user.name=flowbook", "user.email=flowbook@localhost", "commit.gpgsign=false",
                "core.hooksPath=/dev/null", "core.sparseCheckout=false", "core.ignoreStat=false",
                "core.fsmonitor=false", "core.autocrlf=false", "core.safecrlf=false",
                "core.attributesFile=/dev/null")


# Git attributes that change a file between the disk and the history (`wf check` reports them).
CHANGING_ATTRS = ("filter", "ident", "working-tree-encoding", "eol")


def _blob_id(data, hexlen):
    """The git object id of a file with these bytes (SHA-1 or SHA-256 repo)."""
    algo = hashlib.sha256 if hexlen == 64 else hashlib.sha1
    return algo(b"blob %d\0" % len(data) + data).hexdigest()


class Records:
    def __init__(self, s):
        self.s = s
        self.path = s.path
        self._snap = {}
        self.held = []      # folders of faulty tasks, left out of the commit (§2.3 step 2)

    # -------------------------------------------------- layout
    def task_dir(self, task):
        return os.path.join(self.path, "tasks", task)

    def events_path(self, task):
        return os.path.join(self.task_dir(task), "events.jsonl")

    def _git(self, *args, check=False, input=None):
        opts = [x for kv in GIT_SETTINGS for x in ("-c", kv)]
        return subprocess.run(["git", "-C", self.path, *opts, *args], capture_output=True,
                              text=True, env=records_env(), check=check, input=input)

    def ensure_repo(self):
        """Make the records folder its own git repo with its .gitignore. Idempotent: works
        whether or not `init` (T05) made it first. Call it under the lock."""
        os.makedirs(self.path, exist_ok=True)
        dotgit = os.path.join(self.path, ".git")
        if os.path.lexists(dotgit) and not os.path.isdir(dotgit):
            raise RecordError("the records .git is not a folder, so its history may be elsewhere; "
                              "nothing written; run `flowbook check`")
        if not os.path.exists(dotgit):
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
        proc = self._git_bytes("show", f"{rev}:tasks/{task}/events.jsonl")
        return proc.stdout if proc.returncode == 0 else b""

    def _git_bytes(self, *args):
        opts = [x for kv in GIT_SETTINGS for x in ("-c", kv)]
        return subprocess.run(["git", "-C", self.path, *opts, *args], capture_output=True,
                              env=records_env())

    def raw(self, task):
        """The bytes of events.jsonl, or None when there is no such file. A link on the way, or
        anything but a plain file, is a fault: git would commit that as a deletion."""
        p = self.events_path(task)
        if not os.path.lexists(p):
            return None
        real = os.path.join(os.path.realpath(self.path), "tasks", task, "events.jsonl")
        if os.path.realpath(p) != real or not os.path.isfile(p):
            raise RecordError(f"task {task}: events.jsonl is a link or not a plain file; "
                              "not repaired")
        with open(p, "rb") as f:
            return f.read()

    def _revs(self, task):
        """The commits that changed the task's events file, newest first."""
        return self._git("log", "--format=%H", "--", f"tasks/{task}/events.jsonl").stdout.split()

    def last_committed(self, task):
        """(commit, bytes) of the newest committed events file that is not empty, else ("", b"").
        Normally HEAD; older when a deletion was committed (by hand, or by an older flowbook)."""
        head = self.committed(task)
        if head:
            return "HEAD", head
        for rev in self._revs(task):
            data = self.committed(task, rev)
            if data:
                return rev[:12], data
        return "", b""

    def _check_committed(self, task, raw, keep):
        """S1: the committed file must be a prefix of the disk file, and repair never cuts it.
        `raw` is None when the file is missing."""
        rev, head = self.last_committed(task)
        if head and not raw:
            raise RecordError(f"task {task}: events.jsonl is missing or empty, but the records "
                              f"history has it (commit {rev}); a human can restore it from there")
        if not (raw or b"").startswith(head):
            raise RecordError(f"task {task}: events.jsonl differs from the committed record "
                              "(lines removed or changed); not repaired")
        if keep < len(head):
            raise RecordError(f"task {task}: repair would cut committed events; not repaired")

    def uncommitted(self):
        """Tasks whose events.jsonl is not as in HEAD: the only ones `git add -A` could commit a
        half line from. A writer commits last, so one that died is in this list (§2.3 step 2).
        A deleted file is in it too, and a file that an ignore rule hides.
        One git call that compares file metadata; no log is read. Without an answer: every task."""
        out = None
        if os.path.exists(os.path.join(self.path, ".git")):
            out = self._git("--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
                            "--untracked-files=all", "--ignored", "--", LOGS)
        if out is None or out.returncode != 0:
            d = os.path.join(self.path, "tasks")
            names = os.listdir(d) if os.path.isdir(d) else []
        else:
            names = [entry[3:].split("/")[1] for entry in out.stdout.split("\0") if entry]
        return sorted(set(names))

    def unsettled(self):
        """The tasks that the next write looks at (`ops.settle`): those in `uncommitted`, and
        those with events but no task.md."""
        d = os.path.join(self.path, "tasks")
        bare = [t for t in (os.listdir(d) if os.path.isdir(d) else [])
                if os.path.isfile(self.events_path(t)) and os.path.getsize(self.events_path(t))
                and not os.path.isfile(os.path.join(d, t, "task.md"))]
        return sorted({*self.uncommitted(), *bare})

    def tasks_in_history(self):
        """Every task that ever had a committed events file, also when it is gone from disk."""
        if not os.path.exists(os.path.join(self.path, ".git")):
            return []
        out = self._git("log", "-z", "--format=", "--name-only", "--no-renames", "--",
                        LOGS)
        return sorted({name.split("/")[1] for name in out.stdout.split("\0") if "/" in name})

    def ignored(self):
        """Records files that an ignore rule (any source) hides from `git add -A`, except the
        records' own list (`GITIGNORE`). One git call."""
        if not os.path.exists(os.path.join(self.path, ".git")):
            return []
        out = self._git("ls-files", "-z", "--others", "--ignored", "--exclude-standard")
        return [p for p in out.stdout.split("\0") if p and p != ".lock"
                and not p.startswith("usage/") and not p.endswith(TMP_SUFFIX)
                and os.path.basename(p) != ".DS_Store"]        # a Finder file is no record

    def head_entries(self, prefix="tasks/"):
        """{path: (mode, object id)} of the last commit, read with plumbing (no filter)."""
        out = self._git("ls-tree", "-r", "-z", "--full-tree", "HEAD", "--", prefix)
        entries = {}
        for item in out.stdout.split("\0") if out.returncode == 0 else []:
            if "\t" in item:
                meta, path = item.split("\t", 1)
                mode, _, oid = meta.split()
                entries[path] = (mode, oid)
        return entries

    def layout_faults(self):
        """For `wf check`: what keeps the records repo from making a true commit. Cheap: a few
        git calls and one walk of the folder names under tasks/."""
        dotgit = os.path.join(self.path, ".git")
        if not os.path.lexists(dotgit):
            return []
        if not os.path.isdir(dotgit):
            return [".git is not a folder: the records history may be somewhere else"]
        out = []
        top = self._git("rev-parse", "--show-toplevel").stdout.strip()
        if not top or os.path.realpath(top) != os.path.realpath(self.path):
            out.append(f"git works on another folder ({top or 'none'}), for example through "
                       "core.worktree")
        for dirpath, dirnames, files in os.walk(os.path.join(self.path, "tasks")):
            if ".git" in dirnames + files:
                out.append(f"{os.path.relpath(dirpath, self.path)}/.git: a git repo inside the "
                           "records; git does not commit its files")
            dirnames[:] = [d for d in dirnames if d != ".git"]
        out += [f"{p} is a link to another git repo in the last commit"
                for p, (mode, _) in self.head_entries().items() if mode == "160000"]
        files = self._git("ls-files", "-z").stdout
        attrs = self._git("check-attr", "-z", "--stdin", *CHANGING_ATTRS, input=files)
        parts = attrs.stdout.split("\0")
        for path, attr, value in zip(parts[::3], parts[1::3], parts[2::3]):
            if value not in ("unspecified", "unset"):
                out.append(f"{path} has the git attribute {attr}={value}, which changes the file "
                           "on its way into the history")
        out += self._rewritten()
        dry = self._git("add", "-A", "--dry-run", "--ignore-missing")
        if dry.returncode != 0:
            last = dry.stderr.strip().splitlines()[-1:] or ["?"]
            out.append(f"git add fails: {last[0]}")
        return out

    def tasks_in_head(self):
        """The task folders of the last commit, also when they are gone from disk. One git call."""
        if not os.path.exists(os.path.join(self.path, ".git")):
            return []
        out = self._git("ls-tree", "-z", "--name-only", "HEAD", "tasks/")
        return [name.split("/")[1] for name in out.stdout.split("\0") if "/" in name]

    def damaged(self):
        """The tasks that the next write would hold back. Reads only the logs of `unsettled`."""
        out = []
        for task in self.unsettled():
            try:
                self.read(task)
            except RecordError:
                out.append(task)
        return out

    def tail_state(self, task):
        """For `wf check`: "repairable" when the next write drops a torn tail or a half batch of
        this task, "committed" when that tail is already in the git history, else None."""
        try:
            raw = self.raw(task) or b""
            evs, keep = self.parse(raw)
            self.verify(task, evs)
        except RecordError:
            return None
        if keep == len(raw):
            return None
        _, head = self.last_committed(task)
        if not raw.startswith(head):
            return None
        return "repairable" if keep >= len(head) else "committed"

    def history_check(self, task):
        """C2 (§10): every committed version of events.jsonl must be a prefix of the file on
        disk. Returns a list of problems; empty when the record is consistent."""
        try:
            disk = self.raw(task)
            if not disk:            # missing or empty: one problem, not one for each commit
                self._check_committed(task, disk, 0)
                return []
        except RecordError as e:
            return [str(e)]
        problems = []
        for rev in self._revs(task):
            if not disk.startswith(self.committed(task, rev)):
                problems.append(f"task {task}: commit {rev[:12]} holds events that differ from "
                                "the file on disk")
        return problems

    def read(self, task):
        """Read-only view: complete events, a torn tail ignored. Never writes."""
        raw = self.raw(task)
        evs, keep = self.parse(raw or b"")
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
        """Under the lock: remove what a killed writer left behind (temp files, index.lock), and
        index flags, which hide changes from `git status` and `git add`."""
        for dirpath, dirnames, files in os.walk(self.path):
            if ".git" in dirnames:
                dirnames.remove(".git")
            for name in files:
                if name.endswith(TMP_SUFFIX):
                    os.remove(os.path.join(dirpath, name))
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            os.remove(os.path.join(self.path, ".git", "index.lock"))
        hidden = self._flagged()
        if hidden:
            for flag in ("--no-skip-worktree", "--no-assume-unchanged"):    # git takes one at a time
                self._git("update-index", flag, "-z", "--stdin", input="\0".join(hidden))
            more = f" and {len(hidden) - 3} more" if len(hidden) > 3 else ""
            print("flowbook: warning: git index flags hid changes to "
                  f"{', '.join(hidden[:3])}{more} in the records; they are cleared; run "
                  "`flowbook check`", file=sys.stderr)

    def _flagged(self):
        """The files with a skip-worktree (S) or assume-unchanged (lower case) flag. One git call."""
        if not os.path.exists(os.path.join(self.path, ".git")):
            return []
        out = self._git("ls-files", "-v", "-z")
        return [x[2:] for x in out.stdout.split("\0") if x and (x[0] == "S" or x[0].islower())]

    def load_and_repair(self, task, ts):
        """Under the lock: clear leftovers, then repair and load the task being written."""
        self.clear_leftovers()
        return self.repair(task, ts)

    def repair(self, task, ts):
        """Under the lock: drop a torn tail or incomplete batch of one task, verify. Returns
        (events, True if something was dropped)."""
        raw = self.raw(task)
        evs, keep = self.parse(raw or b"")
        self.verify(task, evs)
        self._check_committed(task, raw, keep)
        if keep == len(raw or b""):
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
        self.write_atomic(self.events_path(task), content, point="repairing")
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
    def commit(self, message, paths=()):
        """Commit everything but the task folders in `held`, then check the result: every file in
        `paths` (the logs the command wrote or repaired) and every staged file must be in HEAD
        with the bytes on disk. However git was fooled (a filter, a gitlink, the environment),
        a commit that does not hold them raises NotCommitted. The files on disk are kept; the
        index is reset, so nothing half is left staged."""
        if self.held:       # what was staged by hand for them must not be committed either
            self._git("reset", "-q", "HEAD", "--", *(f":(literal){p}" for p in self.held))
        held = [f":(exclude,literal){p}" for p in self.held]
        add = self._git("add", "-A", "--", ".", *held)
        hidden = [p for p in self.ignored()
                  if not any(p == h or p.startswith(h + "/") for h in self.held)]
        if add.returncode == 0 and hidden:      # an ignore rule never keeps a records file out
            add = self._git("add", "-f", "--", *(f":(literal){p}" for p in hidden),
                            *held)
        fault("committing")
        fault_found = None if add.returncode == 0 else \
            f"git add failed: {add.stderr.strip().splitlines()[-1] if add.stderr.strip() else '?'}"
        staged = []
        if not fault_found:
            fault_found, staged = self._staged_fault()
        if not fault_found and staged:
            done = self._git("commit", "-q", "--no-verify", "-m", message)
            if done.returncode != 0:
                last = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["?"]
                fault_found = f"git commit failed: {last[0]}"
        if not fault_found:
            fault_found = self._head_differs([*paths, *(p for p, gone in staged if not gone)])
        if fault_found:
            self._git("reset", "-q")        # the index only; no file is touched
            raise NotCommitted(f"the records commit was stopped: {fault_found}")
        return True

    def _rewritten(self):
        """The real test behind the attribute list: for each file the next write would stage,
        the object id git would store (`hash-object` without -w: nothing is written, the commit's
        settings apply) against the bytes on disk. Any rewrite shows, whatever caused it."""
        listed = self._git("ls-files", "-z", "-m", "-o", "--exclude-standard").stdout.split("\0")
        paths = sorted(p for p in {*listed, *self.ignored()} if p and "\n" not in p
                       and os.path.isfile(os.path.join(self.path, p))
                       and not os.path.islink(os.path.join(self.path, p)))
        if not paths:
            return []
        ids = self._git("hash-object", "--stdin-paths", input="".join(p + "\n" for p in paths))
        if ids.returncode != 0:
            return ["git cannot hash the changed files (a filter that fails?)"]
        out = []
        for path, oid in zip(paths, ids.stdout.split()):
            with open(os.path.join(self.path, path), "rb") as f:
                if _blob_id(f.read(), len(oid)) != oid:
                    out.append(f"git would store {path} with other bytes than the file on disk "
                               "(a git attribute or filter rewrites it); writes cannot commit")
        return out

    def _head_differs(self, paths):
        """None when each path is in HEAD with the bytes on disk (plumbing; no filter runs)."""
        paths = sorted(set(paths))
        if not paths:
            return None
        out = self._git("ls-tree", "-z", "--full-tree", "HEAD", "--", *paths)
        head = {}
        for item in out.stdout.split("\0") if out.returncode == 0 else []:
            if "\t" in item:
                meta, path = item.split("\t", 1)
                head[path] = meta.split()
        for path in paths:
            mode, _, oid = head.get(path, ("", "", ""))
            try:
                with open(os.path.join(self.path, path), "rb") as f:
                    disk = f.read()
            except OSError:
                return f"{path} cannot be read"
            if not mode.startswith("100") or _blob_id(disk, len(oid)) != oid:
                return f"{path} in the last records commit is not the file on disk"
        return None

    def _blob(self, sha):
        proc = self._git_bytes("cat-file", "blob", sha)
        return proc.stdout if proc.returncode == 0 else None

    def _staged_fault(self):
        """(what is wrong with the staged files or None, [(path, deleted)]). Step 2 looked at the
        files; somebody may have changed them or the index since. Every staged log must be a
        plain file that starts with the committed one. Every staged file must hold the bytes on
        disk. A link to another git repo (gitlink) is refused. Reads only the staged files."""
        hidden = self._flagged()
        if hidden:
            return f"a git index flag hides changes to {hidden[0]}", []
        out = self._git("diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev")
        if out.returncode != 0:
            return "git cannot list the staged files", []
        parts = out.stdout.split("\0")
        staged = [(path, meta.split()[1] == "000000") for meta, path in zip(parts[::2], parts[1::2])]
        return self._staged_fault_in(parts), staged

    def _staged_fault_in(self, parts):
        for meta, path in zip(parts[::2], parts[1::2]):
            _, mode, old, new, _ = meta.split()
            if mode == "160000":
                return f"{path} would be a link to another git repo (a gitlink)"
            if mode.startswith("100"):
                try:
                    with open(os.path.join(self.path, path), "rb") as f:
                        disk = f.read()
                except OSError:
                    return f"{path} cannot be read"
                if _blob_id(disk, len(new)) != new:
                    return f"git would store {path} with other bytes than the file on disk"
            if not (path.startswith("tasks/") and path.endswith("/events.jsonl")
                    and path.count("/") == 2):
                continue
            before = self._blob(old) if old.strip("0") else b""
            if before == b"":       # nothing to lose: a new log, or what a killed first write left
                continue
            if not mode.startswith("100"):      # 000000 is a deletion, 120000 a link
                return f"{path} was deleted or is not a plain file"
            after = self._blob(new)
            if before is None or after is None or not after.startswith(before):
                return f"{path} lost committed events"
        return None

    # -------------------------------------------------- config snapshots (§2.1)
    def snapshot_path(self, version):
        return os.path.join(self.path, "config", f"{version}.json")

    def write_snapshot(self, version, cfg):
        """Keep the config under its version. A file that is already there must be the same config:
        no task is pinned to a changed snapshot."""
        p = self.snapshot_path(version)
        if os.path.exists(p):
            self.load_snapshot(version)
        else:
            self.write_atomic(p, E.canonical(cfg) + b"\n")

    def load_snapshot(self, version):
        """The config a task is pinned to. Its content must have the SHA-256 that is its name."""
        if version not in self._snap:
            try:
                with open(self.snapshot_path(version), "rb") as f:
                    cfg = json.loads(f.read())
                same = hashlib.sha256(E.canonical(cfg)).hexdigest() == version
            except FileNotFoundError:
                raise RecordError(f"config snapshot {version} is missing") from None
            except OSError as e:        # for example a folder in its place
                raise RecordError(f"config snapshot {version} cannot be read ({e.strerror}); a "
                                  "human can restore it from the records history") from None
            except ValueError:          # not JSON, or not text
                same = False
            if not same:
                raise RecordError(f"config snapshot {version} was changed: its content does not "
                                  "match its SHA-256; it is not used; a human can restore it from "
                                  "the records history")
            self._snap[version] = cfg
        return self._snap[version]
