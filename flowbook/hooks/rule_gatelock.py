"""H3: the gate lock (spec §8.8). While the task that owns this worktree is `gate`, `shipped` or
`closed`, worktree edits are denied. The state comes from the status read,
`flowbook task status <task> --json`, called only when a call could write.

- Edit tools: denied for a path inside one of the task's worktrees. The staging folder is left
  open: it is gitignored and never changes the stamp (spec §2.2).
- Shell commands: a shell can write in too many ways to list, so while locked only read-only
  commands (readonly.py) and `flowbook` run, with no write redirect except to /dev/null.
- If the status read fails, the call is denied (fail closed).
"""

import os

from . import readonly
from .rule_paths import _abs, _within, tool_paths

LOCKED = {"gate", "shipped", "closed"}
CLI_NAMES = {"flowbook", "wf"}


def _state(ctx):
    """(locked, reason or None)."""
    try:
        st = ctx.status_reader(ctx.task)
    except Exception as e:         # noqa: BLE001 - fail closed
        return True, (f"Flowbook hook H3: the task status read for {ctx.task} failed ({e}); "
                      "worktree edits are denied until it works.")
    state = st.get("state")
    if state in LOCKED:
        return True, (f"Flowbook hook H3: task {ctx.task} is {state!r}, so worktree edits are "
                      "locked (gate lock). Wait for the gate answer or a new round; reading is "
                      "still allowed.")
    return False, None


def _may_write(c):
    if readonly.writes_by_redirect(c) or any(d for _, _, d in c.redirects):
        return True
    if not c.argv:
        return False
    if not c.prog_dynamic and c.prog in CLI_NAMES:
        return False
    return not readonly.is_read_only(c)


def check(call, ctx):
    if not ctx.task or ctx.status_reader is None:
        return None
    paths = tool_paths(call)
    if paths is not None:                       # any tool that may write a file
        hit = False
        for path in paths:
            a = _abs(path, call.cwd)
            real = os.path.realpath(a)
            if any(_within(real, os.path.realpath(w)) or _within(a, w) for w in ctx.worktrees) \
                    and not (_within(real, os.path.realpath(ctx.staging))
                             or _within(a, ctx.staging)):
                hit = True
        if not hit:
            return None
        locked, reason = _state(ctx)
        return reason if locked else None
    p = call.parsed
    if p is None:
        return None
    if not (p.blobs or p.unsure or any(_may_write(c) for c in p.cmds)):
        return None
    locked, reason = _state(ctx)
    return reason if locked else None
