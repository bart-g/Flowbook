"""The hook programs: `pre-tool-use` (H1, H2, H3, the `human` rule, protected paths, inline
code) and `stop` (H4).

Claude Code runs them with the hook input as JSON on stdin (run.py is the launcher). A deny is
printed as Claude Code's PreToolUse answer and the program exits 0. An allowed call prints
nothing: printing "allow" would skip Claude Code's own permission prompt.

Fail closed: any error, bad input, a command the reader cannot pin down, too
much to read, or a run past the internal deadline (well under Claude Code's 30 s hook timeout) is
a deny.
"""

import argparse
import json
import os
import signal
import sys
import time
from dataclasses import dataclass

from . import (rule_gatelock, rule_git, rule_human, rule_inline, rule_paid_build, rule_paths,
               rule_post, shell, stop_status)

DEADLINE_S = 20

# The PreToolUse rules, in order; the first deny wins. Each is `check(call, ctx) -> reason|None`.
PRE_TOOL_RULES = [
    ("human", rule_human.check),
    ("paths", rule_paths.check),
    ("git", rule_git.check),
    ("post", rule_post.check),
    ("inline", rule_inline.check),
    ("gatelock", rule_gatelock.check),
    ("paid_build", rule_paid_build.check),   # H2 last: it uses up an approval (decision M2-6)
]


@dataclass
class Call:
    tool: str
    input: dict
    cwd: str
    parsed: object = None          # shell.Parsed for a call that runs a shell command

    @property
    def mcp(self):
        return self.tool.startswith("mcp__")


def _unsure_reason(parsed):
    what, instead = parsed.unsure[0]
    return (f"Flowbook hook: {what}, so the hook cannot tell what will run; denied. "
            f"{instead[0].upper() + instead[1:]}.")


def judge(event, ctx, rules=None):
    """The deny reason for one PreToolUse input, or None when the call may run."""
    if not isinstance(event, dict):
        return "Flowbook hook: the hook input is not an object; denied."
    tool = event.get("tool_name")
    inp = event.get("tool_input")
    if not isinstance(tool, str) or not isinstance(inp, dict):
        return "Flowbook hook: the hook input has no tool name or tool input; denied."
    cwd = event.get("cwd") or os.getcwd()
    call = Call(tool, inp, cwd)
    command = inp.get("command")
    if not call.mcp and command is not None:       # Bash, and any tool that runs a command line
        if not isinstance(command, str):
            return "Flowbook hook: the command is not text, so it cannot be judged; denied."
        try:
            call.parsed = shell.parse(command, cwd)
        except (shell.TooDeep, shell.OverBudget) as e:
            return f"Flowbook hook: {e}; denied. Write the command plainly."
        if call.parsed.unsure:
            return _unsure_reason(call.parsed)
    for name, check in (rules if rules is not None else PRE_TOOL_RULES):
        try:
            reason = check(call, ctx)
        except Exception as e:     # noqa: BLE001 - fail closed
            return (f"Flowbook hook error in rule {name!r} ({type(e).__name__}: {e}); "
                    "denied to be safe. Tell the manager.")
        if reason:
            return reason
    return None


def judge_parsed(text, ctx, cwd):
    """Judge a shell text as if typed (git `!` aliases)."""
    return judge({"tool_name": "Bash", "tool_input": {"command": text}, "cwd": cwd}, ctx)


class _Alarm:
    """The deadline covers the rules too (NS5): a timer raises OverBudget in whatever runs, again
    every half second in case a rule swallows it."""

    def __init__(self, deadline):
        self.left = max(0.01, deadline - time.monotonic())
        self.on = True

    def _fire(self, *_):
        if self.on:
            raise shell.OverBudget("judging took too long")

    def __enter__(self):
        self.old = signal.signal(signal.SIGALRM, self._fire)
        signal.setitimer(signal.ITIMER_REAL, self.left, 0.5)

    def __exit__(self, *_):
        self.on = False
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, self.old)


def deny_answer(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _args(argv):
    p = argparse.ArgumentParser(prog="flowbook-hook", allow_abbrev=False)
    p.add_argument("event", choices=("pre-tool-use", "stop"))
    p.add_argument("--task")
    p.add_argument("--project")
    p.add_argument("--worktree", action="append", default=[])
    p.add_argument("--authority", action="append", default=[], help="key=value, §6.4")
    p.add_argument("--records")
    p.add_argument("--staging")
    p.add_argument("--paid-build", action="append", default=[])
    p.add_argument("--approvals")
    p.add_argument("--settings-file")
    return p.parse_args(argv)


def main(argv=None, stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    argv = sys.argv[1:] if argv is None else argv
    deadline = time.monotonic() + DEADLINE_S
    if argv[:1] == ["stop"]:
        event = None
        try:
            event = json.loads(stdin.read(1 << 20))
            answer = stop_status.judge(event)
        except Exception as e:     # noqa: BLE001
            answer = {"decision": "block",
                      "reason": f"Flowbook hook H4 could not read the turn ({e}). End your turn "
                                "with a line that starts with `STATUS:`."}
        if not (answer and answer.get("decision") == "block"):
            try:                   # Stop is shared with T29: busy state, fail open and silent
                from . import usage
                usage.record_stop(argv[1:], event, os.environ)
            except Exception:      # noqa: BLE001
                pass
        if answer:
            stdout.write(json.dumps(answer))
        return 0
    try:
        from . import context
        args = _args(argv)
        with _Alarm(deadline):
            raw = stdin.read(shell.MAX_READ)
            event = json.loads(raw)
            shell.reset_budget(deadline)
            reason = judge(event, context.from_args(args, event, deadline))
        if reason is None and time.monotonic() > deadline:
            reason = "Flowbook hook: judging took too long; denied to be safe."
    except (Exception, SystemExit) as e:   # noqa: BLE001 - fail closed, bad arguments included
        reason = f"Flowbook hook error ({type(e).__name__}: {e}); denied to be safe."
    if reason:
        stdout.write(json.dumps(deny_answer(reason)))
    return 0
