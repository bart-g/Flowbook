"""The per-worker Claude Code settings that carry the hooks (T16 AC5, G1 decision 9).

`worker_settings_json(...)` builds the text when a worker is started; the backend adapter checks
it, writes it to a settings file itself and passes `claude --settings <file>` (decisions M2-10
and M2-14; docs/hooks.md says what it returns and what the adapter must check). Nothing in `~/.claude` changes; the
backend's own Claude integration is not used. Hooks from `--settings` add to the user's own hooks.

Everything the hooks decide on is fixed here, at spawn (review B1): authority, the records and
staging folders, the paid-build patterns and the approvals folder. They are read from the
project config here (the manager side), never by the hook in the agent's session. The paid-build
patterns of the config and of the task's pinned config are always in; a caller can only add to
them (decision M2-15).
"""

import json
import os
import shlex
import sys

RUN_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")
USAGE_RUN_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage_run.py")
TIMEOUT_S = 30      # Claude Code's limit; the hook denies on its own after entry.DEADLINE_S
COMMAND_MAX = 1 << 16   # bytes; systems refuse to start a longer one (Linux: 128 KiB per argument)
USAGE_TIMEOUT_S = 10    # usage hooks and the guard fail open; a slow one must not hold a turn
# Claude Code hook event -> usage_run.py event (T29); the status line is `status`.
USAGE_HOOKS = (("SessionStart", "session-start"), ("PreCompact", "pre-compact"),
               ("UserPromptSubmit", "prompt"), ("StopFailure", "stop-failure"),
               ("SessionEnd", "session-end"))


def _from_config(project, cfg=None):
    from .. import config, records
    cfg = config.load_config(project) if cfg is None else cfg
    authority = dict(config.DEFAULTS["authority"], **(cfg.get("authority") or {}))
    return authority, records.settings(cfg, project)


def config_paid_builds(project, task, cfg=None):
    """The patterns every worker of `task` gets: `paid_builds` of the project config, then those
    only the task's pinned config has (spec §6.5), each once. So a pattern taken out of the config
    still holds for the task until a human migrates it. A task with no record has the first part
    only. ConfigError if the record or its pinned config cannot be read."""
    from .. import config, machine, ops, records
    cfg = config.load_config(project) if cfg is None else cfg
    try:
        ctx = ops.Context(project, cfg, {"kind": "cli", "id": "hooks"})
        version = ops.load(ctx, task)["config_version"]
        pinned = ctx.records.load_snapshot(version) if version else {}
    except (machine.Refused, records.RecordError, OSError, ValueError) as e:
        raise config.ConfigError([config.Problem("task.pinned_config", str(task), str(e))]) from None
    return _unique([*cfg.get("paid_builds", ()), *pinned.get("paid_builds", ())])


def _unique(patterns):
    return list(dict.fromkeys(patterns))


def _hook(cmd, timeout=TIMEOUT_S):
    command = shlex.join(cmd)
    if len(command.encode("utf-8", "surrogateescape")) > COMMAND_MAX or "\0" in command:
        raise ValueError(f"the hook command is over {COMMAND_MAX} bytes or holds a NUL character, "
                         "so it could not start and would deny nothing")
    return [{"type": "command", "timeout": timeout, "command": command}]


def worker_settings(task, project, worktrees, python=None, authority=None, records=None,
                    staging=None, paid_builds=(), approvals=None, settings_file=None, usage=True):
    """The settings object: PreToolUse for every tool and Stop (H4), and with `usage` (T29) the
    status line and the usage and lifecycle hooks, which write `<records>/usage/<task>.jsonl`;
    the Stop command then also records the busy state. `python` must be 3.11 or later (default:
    the running one). Missing `authority`/`records` are read from the project config now. The
    patterns of `config_paid_builds` always come first; `paid_builds` can only add more. Without a
    valid config, or when the task's pinned one cannot be read, this raises ConfigError."""
    from .. import config
    python = python or sys.executable
    cfg = config.load_config(project)
    a, rs = _from_config(project, cfg)
    patterns = config_paid_builds(project, task, cfg)
    if authority is None or records is None:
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
    for p in _unique([*patterns, *(paid_builds or ())]):
        argv += ["--paid-build", p]
    if approvals:
        argv += ["--approvals", approvals]
    if settings_file:
        argv += ["--settings-file", settings_file]
    stop = [python, "-I", "-S", "-B", RUN_PY, "stop"]
    out = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": _hook(argv)}]}}
    if usage:
        tail = ["--task", task, "--records", records]
        stop += tail
        run = lambda event: [python, "-I", "-S", "-B", USAGE_RUN_PY, event, *tail]  # noqa: E731
        out["statusLine"] = {"type": "command", "command": shlex.join(run("status"))}
        for key, event in USAGE_HOOKS:
            out["hooks"][key] = [{"hooks": _hook(run(event), USAGE_TIMEOUT_S)}]
    out["hooks"]["Stop"] = [{"hooks": _hook(stop)}]
    return out


def manager_settings(project, python=None, records=None, prefix=None):
    """The manager's settings (T29): the turn-end guard on Stop, and its off/on switch on
    UserPromptSubmit. Passed with `claude --settings` when the manager session starts. With
    `prefix` (the workers' name prefix) only a watcher of this project's workers counts."""
    from .guard import PREFIX_RE
    python = python or sys.executable
    if prefix is not None and not PREFIX_RE.fullmatch(prefix):
        raise ValueError(f"--prefix {prefix!r} must match {PREFIX_RE.pattern}")
    if records is None:
        records = _from_config(project)[1].path
    tail = ["--project", project, "--records", records] + (["--prefix", prefix] if prefix else [])
    run = lambda event: [python, "-I", "-S", "-B", USAGE_RUN_PY, event, *tail]  # noqa: E731
    return {"hooks": {"Stop": [{"hooks": _hook(run("manager-stop"), USAGE_TIMEOUT_S)}],
                      "UserPromptSubmit": [{"hooks": _hook(run("manager-prompt"),
                                                           USAGE_TIMEOUT_S)}]}}


def worker_settings_json(*args, **kw):
    return json.dumps(worker_settings(*args, **kw), indent=2) + "\n"


PROG = "flowbook.hooks.settings"


class _UsageError(Exception):
    pass


def _main(argv, stdout=None, stderr=None):
    """`python3 -m flowbook.hooks.settings manager --project <dir> [--records <dir>]
    [--prefix <p>]`: print the manager's settings JSON, for `claude --settings "$(...)"`.
    Any bad input prints one line on stderr, nothing on stdout, and exits 2."""
    import argparse
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise _UsageError(message)

    p = Parser(prog=PROG, add_help=False)
    p.add_argument("who", choices=("manager",))
    p.add_argument("--project", required=True)
    p.add_argument("--records", help="the records folder (default: from the project config)")
    p.add_argument("--prefix", help="the workers' name prefix, as given to the watcher")
    try:
        a = p.parse_args(argv)
        project = os.path.abspath(a.project)
        if not os.path.isdir(project):
            raise _UsageError(f"--project {project} is not a folder")
        records = os.path.abspath(a.records) if a.records else None
        text = json.dumps(manager_settings(project, records=records, prefix=a.prefix),
                          indent=2) + "\n"
    except Exception as e:        # noqa: BLE001 - one line, never a traceback (N8)
        msg = " ".join(str(e).split()) or type(e).__name__
        stderr.write(f"{PROG}: error: {msg[:300]}\n")
        return 2
    stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
