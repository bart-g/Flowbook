"""The outbox (spec §2.2, §3.4, §8.9): numbered drafts of anything to be posted.

- `add` takes a draft from the task's staging folder into `outbox/<n>.md`. The CLI reads the file
  once, scans those bytes, copies them and records their SHA-256 itself. The caller gives only the
  file name and the target; it never gives a number, a hash or a path in the records.
- `approve` writes `outbox.approved` for the numbers a human names. It uses the actor and channel
  of the context, so the state machine refuses it on the `agent` channel (§7.1). The human channel
  itself (tty challenge, one-time code) is T07.
- Nothing here posts. Posting is a pack adapter, out of scope here.
"""

import hashlib
import os
import re

from . import ops
from .machine import Refused

NUMBER = re.compile(r"[1-9][0-9]*\Z", re.ASCII)


def _draft_rel(n):
    return f"outbox/{n}.md"


def _check_name(file):
    if not isinstance(file, str) or not file.strip():
        raise Refused("name the draft file, relative to the task's staging folder")
    if os.path.isabs(file) or ".." in file.replace("\\", "/").split("/"):
        raise Refused(f"draft path {file!r} must be relative to the task's staging folder, "
                      "without '..'")
    if os.path.normpath(file) in (".", ""):
        raise Refused(f"draft path {file!r} names no file")


def add(ctx, task, file, target):
    """`outbox.drafted` for one file in `<home worktree>/<records.staging>/<task>/`."""
    _check_name(file)
    if not isinstance(target, str) or not target.strip():
        raise Refused("a draft needs a target (for example change-request-comment)")
    held = {}

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {task} does not exist")
        base = os.path.join(st["repos"][0]["worktree"], ctx.settings.staging)
        src = os.path.join(base, task, file)
        if os.path.realpath(src) != os.path.join(os.path.realpath(base), task,
                                                 os.path.normpath(file)):
            raise Refused(f"draft path {file!r} goes through a link; refused")
        if os.path.islink(src) or not os.path.isfile(src):
            raise Refused(f"no regular file {file!r} in the task's staging folder")
        with open(src, "rb") as f:
            data = f.read()           # read once: these bytes are hashed, scanned and copied
        if not data:
            raise Refused(f"draft {file!r} is empty")
        n = max([int(k) for k in st["outbox"]] or [0]) + 1
        held["file"] = (f"outbox draft {file}", data,
                        os.path.join(ctx.records.task_dir(task), _draft_rel(n)))
        return [ops._ev(ctx, "outbox.drafted", {
            "n": n, "path": _draft_rel(n), "sha256": hashlib.sha256(data).hexdigest(),
            "target": target})]
    return ops._transact(ctx, task, build, lambda st, batch: [held["file"]])[-1]


def parse_numbers(tokens):
    """The draft numbers a human named. A yes without numbers, a word, a list in one token, zero
    or a repeated number is refused: the human must name each draft."""
    tokens = list(tokens)
    if not tokens:
        raise Refused("an approval must name the draft numbers, for example: post T1 1 3")
    out = []
    for t in tokens:
        if not isinstance(t, str) or not NUMBER.match(t):
            raise Refused(f"{t!r} is not a draft number; name each draft by its number")
        if int(t) in out:
            raise Refused(f"draft {t} is named twice")
        out.append(int(t))
    return sorted(out)


def approve(ctx, task, tokens):
    """`outbox.approved` for exactly the named drafts, with the SHA-256 of each file on disk.
    The machine refuses it unless the actor is human on a human channel, every number is
    `drafted`, and each file still has its drafted SHA-256 (§8.9)."""
    numbers = parse_numbers(tokens)
    tdir = ctx.records.task_dir(task)

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {task} does not exist")
        drafts = []
        for n in numbers:
            p = os.path.join(tdir, _draft_rel(n))
            drafts.append({"n": n, "sha256": ops._sha_file(p) if os.path.isfile(p) else None})
        return [ops._ev(ctx, "outbox.approved", {"drafts": drafts})]
    return ops._transact(ctx, task, build)[-1]


def status(ctx, task):
    """Each draft with its state. A `drafted` or `approved` draft whose file no longer has the
    recorded SHA-256 shows `changed`: it cannot be approved or posted (§8.9). Read only."""
    st = ops.load(ctx, task)
    tdir = ctx.records.task_dir(task)
    rows = []
    for key in sorted(st["outbox"], key=int):
        o, n = st["outbox"][key], int(key)
        state = o["state"]
        if state in ("drafted", "approved"):
            p = os.path.join(tdir, _draft_rel(n))
            if not os.path.isfile(p) or ops._sha_file(p) != o["sha256"]:
                state = "changed"
        rows.append({"n": n, "target": o["target"], "state": state, "path": _draft_rel(n),
                     "sha256": o["sha256"]})
    return rows
