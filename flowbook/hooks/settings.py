"""The per-worker Claude Code settings that carry the hooks (T16 AC5, G1 decision 9).

`worker_settings_json(...)` builds the text when a worker is started; the backend adapter checks
it and passes it inline, `claude --settings '<json>'` (decision M2-10; docs/hooks.md says what it
returns and what the adapter must check). Nothing in `~/.claude` changes; the
backend's own Claude integration is not used. Hooks from `--settings` add to the user's own hooks.

Everything the hooks decide on is fixed here, at spawn (review B1): authority, the records and
staging folders, the paid-build patterns and the approvals folder. They are read from the
project config by the adapter (the manager side), never by the hook in the agent's session.
"""

import json
import os
import shlex
import sys

RUN_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")
TIMEOUT_S = 30      # Claude Code's limit; the hook denies on its own after entry.DEADLINE_S


def _from_config(project):
    from .. import config, records
    cfg = config.load_config(project)
    authority = dict(config.DEFAULTS["authority"], **(cfg.get("authority") or {}))
    return authority, records.settings(cfg, project)


def worker_settings(task, project, worktrees, python=None, authority=None, records=None,
                    staging=None, paid_builds=(), approvals=None, settings_file=None):
    """The settings object: PreToolUse for every tool and Stop (H4). `python` must be 3.11 or
    later (default: the running one). Missing `authority`/`records` are read from the project
    config now."""
    python = python or sys.executable
    if authority is None or records is None:
        a, rs = _from_config(project)
        authority = a if authority is None else authority
        if records is None:
            records = rs.path
        if staging is None:
            staging = rs.staging if os.path.isabs(rs.staging) else \
                os.path.join(worktrees[0], rs.staging)
    argv = [python, "-I", "-S", "-B", RUN_PY, "pre-tool-use", "--task", task,
            "--project", project, "--records", records]
    if staging:
        argv += ["--staging", staging]
    for w in worktrees:
        argv += ["--worktree", w]
    for k in sorted(authority):
        argv += ["--authority", f"{k}={authority[k]}"]
    for p in paid_builds:
        argv += ["--paid-build", p]
    if approvals:
        argv += ["--approvals", approvals]
    if settings_file:
        argv += ["--settings-file", settings_file]
    hook = lambda cmd: [{"type": "command", "timeout": TIMEOUT_S,  # noqa: E731
                         "command": shlex.join(cmd)}]
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": hook(argv)}],
                      "Stop": [{"hooks": hook([python, "-I", "-S", "-B", RUN_PY, "stop"])}]}}


def worker_settings_json(*args, **kw):
    return json.dumps(worker_settings(*args, **kw), indent=2) + "\n"
