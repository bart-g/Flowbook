"""H3: the gate lock (spec §8.8). While the task that owns this worktree is `gate`, `shipped` or
`closed`, worktree edits are denied. The state comes from the status read,
`flowbook task status <task> --json`, called only when a call could write.

- Edit tools: denied for a path inside one of the task's worktrees. The staging folder is left
  open: it is gitignored and never changes the stamp (spec §2.2).
- Shell commands: a shell can write in too many ways to list, so while locked only read-only
  commands (readonly.py) and `flowbook` run, with no write redirect except to /dev/null.
- If the status read fails, the call is denied (fail closed).

While the stage is read only (decision M2-21: the same read says `read_only`), the edit tools are
denied too, the staging folder left open. Shell commands are not judged then, because a read-only
stage may run builds and tests: `flowbook stage done` refuses if the worktree changed.
"""

import os

from . import readonly
from .rule_paths import _abs, _within, tool_paths

LOCKED = {"gate", "shipped", "closed"}
CLI_NAMES = {"flowbook", "wf"}


def _reasons(ctx):
    """(reason to deny a shell write, reason to deny an edit of a worktree file), each or None."""
    try:
        st = ctx.status_reader(ctx.task)
    except Exception as e:         # noqa: BLE001 - fail closed
        why = (f"Flowbook hook H3: the task status read for {ctx.task} failed ({e}); "
               "worktree edits are denied until it works.")
        return why, why
    state = st.get("state")
    if state in LOCKED:
        why = (f"Flowbook hook H3: task {ctx.task} is {state!r}, so worktree edits are "
               "locked (gate lock). Wait for the gate answer or a new round; reading is "
               "still allowed.")
        return why, why
    if st.get("read_only"):
        return None, (f"Flowbook hook H3: this stage of task {ctx.task} is read only, so files in "
                      f"the worktree may not change. Write in the staging folder ({ctx.staging}); "
                      "if a file must change, say so in your findings or your handoff.")
    return None, None


def _may_write(c):
    if readonly.writes_by_redirect(c) or any(d for _, _, d in c.redirects):
        return True
    if not c.argv:
        return False
    if not c.prog_dynamic and c.prog in CLI_NAMES:
        return False
    return not readonly.is_read_only(c)


def _in_worktree(path, cwd, ctx):
    """True when `path` is in one of the task's worktrees and not in the staging folder."""
    a = _abs(path, cwd)
    real = os.path.realpath(a)
    if _within(real, os.path.realpath(ctx.staging)) or _within(a, ctx.staging):
        return False
    return any(_within(real, os.path.realpath(w)) or _within(a, w) for w in ctx.worktrees)


def check(call, ctx):
    if not ctx.task or ctx.status_reader is None:
        return None
    paths = tool_paths(call)
    if paths is not None:                       # any tool that may write a file
        if not any(_in_worktree(path, call.cwd, ctx) for path in paths):
            return None
        return _reasons(ctx)[1]
    p = call.parsed
    if p is None:
        return None
    if not (p.blobs or p.unsure or any(_may_write(c) for c in p.cmds)):
        return None
    return _reasons(ctx)[0]
