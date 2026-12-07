"""Worktree stamp (spec §4.1, §4.4): `git write-tree` on a temporary copy of the index."""

import hashlib
import os
import shutil
import subprocess
import tempfile


class StampError(RuntimeError):
    pass


def _git(worktree, *args, env=None):
    proc = subprocess.run(["git", "-C", worktree, *args], capture_output=True, text=True,
                          env=env)
    if proc.returncode != 0:
        raise StampError(f"git {' '.join(args)} failed in {worktree}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def tree(worktree):
    """The stamp of one worktree. The real index is never touched."""
    if not os.path.isdir(worktree):
        raise StampError(f"worktree is gone: {worktree}")
    idx = _git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index")
    d = tempfile.mkdtemp(prefix="flowbook-stamp-")
    try:
        tmp = os.path.join(d, "index")
        if os.path.isfile(idx):
            shutil.copyfile(idx, tmp)
        env = dict(os.environ, GIT_INDEX_FILE=tmp)
        _git(worktree, "add", "-A", env=env)
        return _git(worktree, "write-tree", env=env)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def compute(repos):
    """The stamp object {repo id: tree} for a task's repos."""
    return {r["id"]: tree(r["worktree"]) for r in repos}


def short(st):
    """Display form: first 12 hex of sha256 over sorted `<id>=<tree>` lines."""
    if not st:
        return "-"
    text = "".join(f"{k}={v}\n" for k, v in sorted(st.items()))
    return hashlib.sha256(text.encode()).hexdigest()[:12]
