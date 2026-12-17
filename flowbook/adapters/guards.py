"""Pure checks for backend adapters: names, inputs for the agent, task paths, dialog screens.

No I/O beyond checking that a path exists. A failed check raises Refused. What a check lets through reaches an agent's command line
or its input box, so the rules are allow-lists, not deny-lists.

Native args for the agent (after the model), allow-list:
  --settings <file>        per-worker hooks and settings (T16, T29): an absolute path to an
                           existing file; never inline JSON, which could loosen permissions
  --add-dir <dir>          one more folder the agent may read and edit: an absolute path to an
                           existing folder, never / and never the home folder itself
  --session-id <uuid>      a fixed session id, so the session log path is known
  --permission-mode default|plan
What a settings file holds is T16's job. Every other flag is refused, so no flag can loosen
permissions (for example
--dangerously-skip-permissions, --permission-mode bypassPermissions or acceptEdits, --allowedTools).
"""

import os
import re

NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
ACTOR_RE = re.compile(r"[a-z]+:\S+")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}")
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
TASK_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")      # spec §2.1
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ARG_VALUES = {"--settings": None, "--add-dir": None, "--session-id": UUID_RE,
              "--permission-mode": re.compile(r"default|plan")}
# control chars except \t and \n; line separators; direction marks and overrides
TEXT_BAD = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")
KINDS = ("claude",)
PATH_ARGS = {"--settings": os.path.isfile, "--add-dir": os.path.isdir}
DIALOG_TAIL = 12          # a dialog is judged from the last non-empty lines of the screen only
DIALOG_MARKS = (          # (kind, text), first match wins; case is ignored
    ("trust", "Yes, I trust this folder"),
    ("trust", "Is this a project you created or one you trust"),
    ("permission", "Do you want to proceed?"),
    ("survey", "Enter to select"),
    ("other", "Esc to cancel"),
    ("other", "Enter to confirm"),
    ("other", "❯ 1."),
)


class Refused(Exception):
    """The adapter will not do this; `code` says why, the message says what a person can do."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def check(pattern, value, code, what):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Refused(code, f"{what} {value!r} must match {pattern.pattern}")
    return value


def check_branch(branch):
    check(BRANCH_RE, branch, "bad_branch", "branch")
    if ".." in branch or branch.endswith((".", "/", ".lock")):
        raise Refused("bad_branch", f"branch {branch!r} is not a safe git branch name")
    return branch


def check_args(args):
    """Native agent args: pairs of an allowed flag and a plain value."""
    args = list(args)
    if len(args) % 2:
        raise Refused("bad_args", f"args {args!r} must be flag and value pairs")
    for flag, value in zip(args[::2], args[1::2]):
        if flag not in ARG_VALUES:
            raise Refused("bad_args", f"flag {flag!r} is not allowed; allowed: {sorted(ARG_VALUES)}")
        rule = ARG_VALUES[flag]
        if (not isinstance(value, str) or not value or value.startswith("-") or TEXT_BAD.search(value)
                or "\n" in value or (rule is not None and not rule.fullmatch(value))
                or (flag in PATH_ARGS and not _safe_path(value, PATH_ARGS[flag]))):
            raise Refused("bad_args", f"value {value!r} for {flag} is not allowed")
    return args


def _safe_path(value, exists):
    """An absolute path that exists; not / and not the home folder itself."""
    norm = os.path.normpath(value)
    return (os.path.isabs(value) and exists(value)
            and norm not in ("/", "//", os.path.normpath(os.path.expanduser("~"))))


def check_text(text):
    """Prompt text: no carriage return, escape or other control characters (tab, newline allowed)."""
    if not isinstance(text, str) or not text.strip() or TEXT_BAD.search(text):
        raise Refused("bad_text", "prompt text must be non-empty, with no control characters "
                                  "other than newline and tab")
    return text


def inbox_dir(worktree, task, staging=".flowbook/staging"):
    """The steering inbox of a task: in its staging folder, outside the task record (M2-5)."""
    check(TASK_RE, task, "bad_task", "task id")
    parts = os.path.normpath(staging or ".").split(os.sep)
    if os.path.isabs(staging or "") or parts in (["."], [""]) or ".." in parts:
        raise Refused("bad_staging", f"staging {staging!r} must be a folder inside the worktree")
    return os.path.join(worktree, staging, task, "inbox")


def classify_screen(text):
    """The dialog the bottom of the screen shows: trust, permission, survey, other, or None.

    Case is ignored: Claude Code 2.1.351 writes "enter to confirm · esc to cancel" (T14 live).
    """
    tail = "\n".join([ln for ln in text.splitlines() if ln.strip()][-DIALOG_TAIL:]).lower()
    for kind, mark in DIALOG_MARKS:
        if mark.lower() in tail:
            return kind
    return None
