"""Pure checks for backend adapters: names, inputs for the agent, task paths, dialog screens.

No I/O beyond checking that a path exists. A failed check raises Refused. What a check lets through reaches an agent's command line
or its input box, so the rules are allow-lists, not deny-lists.

Native args for the agent (after the model), allow-list; each value is one word, with no
whitespace, so it stays one argument however the backend quotes it:
  --add-dir <dir>          one more folder the agent may read and edit: an absolute path to an
                           existing folder, never / and never the home folder itself
  --session-id <uuid>      a fixed session id, so the session log path is known
  --permission-mode default|plan
Every other flag is refused, so no flag can loosen permissions (for example
--dangerously-skip-permissions, --permission-mode bypassPermissions or acceptEdits, --allowedTools).
Settings are not a native arg (decision M2-10): the only settings an agent gets are Flowbook's hook
settings, through their own input, checked by check_hook_settings; an agent never starts without.
"""

import json
import os
import re
import shlex
import sys

NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
ACTOR_RE = re.compile(r"[a-z]+:\S+")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}")
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
TASK_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")      # spec §2.1
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ARG_VALUES = {"--add-dir": None, "--session-id": UUID_RE,
              "--permission-mode": re.compile(r"default|plan")}
# control chars except \t and \n; line separators; direction marks and overrides
TEXT_BAD = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")
KINDS = ("claude",)
PATH_ARGS = {"--add-dir": os.path.isdir}
# Hook settings (docs/hooks.md, "What the adapter must check"): the flags of the PreToolUse hook
# command, the characters a word of it may hold, and those the inline JSON may hold. None of
# ;|&$`\<>()!#, quotes or a line break: however a shell quotes it, nothing in it can run.
HOOK_FLAGS = ("--task", "--project", "--records", "--staging", "--worktree", "--authority",
              "--paid-build", "--approvals")
HOOK_WORD = re.compile(r"[A-Za-z0-9 _./:=,+@%*?~-]+")
SAFE_INLINE = re.compile(r"[A-Za-z0-9 _./:=,+@%*?~{}\[\]\"'-]*")
MAX_HOOK_TEXT = 1 << 16   # the builder's text for a few worktrees and patterns is about 2 KB
DIALOG_TAIL = 12          # a dialog is judged from the last non-empty lines of the screen only
DIALOG_MARKS = (          # (kind, text), first match wins; case is ignored
    ("trust", "Yes, I trust this folder"),
    ("trust", "Is this a project you created or one you trust"),
    ("permission", "Do you want to proceed?"),
    ("survey", "Enter to select"),
    ("auto_mode", "Teach auto mode about your environment"),   # T13 F7, recorded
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
                or re.search(r"\s", value) or (rule is not None and not rule.fullmatch(value))
                or (flag in PATH_ARGS and not _safe_path(value, PATH_ARGS[flag]))):
            raise Refused("bad_args", f"value {value!r} for {flag} is not allowed")
    return args


def check_hook_settings(text, path, task, repo=None):
    """The text settings.worker_settings_json made for the worker of `task` at `path`, else Refused.

    The hook command is read back into the builder's inputs, and the builder is called again with
    the Python running Flowbook and with authority, records and staging from the project config
    (review S2). Its text must equal `text` exactly: no other key, hook, event, spacing, command or
    value. `--project` must be `repo` when given. Returns the rebuilt object as one line of JSON,
    for the agent's --settings (decision M2-10), never the caller's own object (S3).
    """
    from flowbook import config
    from flowbook.hooks import settings

    def no(why):
        return Refused("bad_hook_settings", f"hook settings refused: {why}. Pass the text of "
                                            "settings.worker_settings_json unchanged")
    if type(text) is not str or len(text) > MAX_HOOK_TEXT:
        raise no("a worker never starts without hooks; they are the builder's text, a str")
    check(TASK_RE, task, "bad_task", "task id")
    try:
        pre = json.loads(text)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        words = shlex.split(pre) if isinstance(pre, str) else []
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise no("it is not the builder's JSON") from None
    if words[1:6] != ["-I", "-S", "-B", settings.RUN_PY, "pre-tool-use"] or len(words) % 2:
        raise no("the hook command is not the builder's")
    if words[0] != sys.executable:
        raise no(f"the hook Python {words[0]!r} is not the one running Flowbook")
    kw = {"worktrees": [], "authority": {}, "paid_builds": []}
    for flag, value in zip(words[6::2], words[7::2]):
        key = flag[2:].replace("-", "_")
        if flag not in HOOK_FLAGS or not HOOK_WORD.fullmatch(value):
            raise no(f"{flag} {value!r} is not allowed")
        if flag == "--authority":
            name, _, setting = value.partition("=")
            kw["authority"][name] = setting
        elif flag in ("--worktree", "--paid-build"):
            kw[key + "s"].append(value)
        elif key in kw:
            raise no(f"{flag} is given twice")
        else:
            kw[key] = value
    project, worktrees = kw.pop("project", ""), kw.pop("worktrees")
    if kw.pop("task", None) != task:
        raise no(f"--task is not {task}, the task of the worker being started")
    paths = [project] + worktrees + [kw.get(k, "/") for k in ("records", "staging", "approvals")]
    if not all(os.path.isabs(p) for p in paths):
        raise no("--project, --worktree, --records, --staging and --approvals must be absolute")
    if repo is not None and os.path.normpath(repo) != os.path.normpath(project):
        raise no(f"--project is not {repo!r}, the repository of the worker being started")
    if not path or os.path.normpath(path) not in map(os.path.normpath, worktrees):
        raise no(f"the worktree {path!r} of the worker being started is not among --worktree")
    own = os.path.join(project, ".flowbook", "approvals")
    if kw.get("approvals", own) != own:
        raise no(f"--approvals must be left out or be {own}, which agents cannot write")
    try:
        rebuilt = settings.worker_settings_json(task, project, worktrees, python=sys.executable,
                                                paid_builds=kw["paid_builds"],
                                                approvals=kw.get("approvals"))
    except (config.ConfigError, OSError, ValueError) as e:
        raise no(f"the project config cannot be read ({str(e).splitlines()[0][:120]})") from None
    if rebuilt != text:
        raise no("it differs from what the builder makes from the project config: check "
                 "authority, records and staging")
    inline = json.dumps(json.loads(rebuilt))
    if not SAFE_INLINE.fullmatch(inline):
        raise no("it holds a character a shell could act on")
    return inline


def hook_args(text, path, task, repo=None):
    """The agent's --settings for hook settings `text`; see check_hook_settings."""
    return ["--settings", check_hook_settings(text, path, task, repo)]


def _safe_path(value, exists):
    """An absolute path that exists; not / and not the home folder itself."""
    norm = os.path.normpath(value)
    return (os.path.isabs(value) and exists(value)
            and norm not in ("/", "//", os.path.normpath(os.path.expanduser("~"))))


def check_text(text):
    """Prompt text: no carriage return, escape or other control characters (tab, newline allowed),
    and no leading ! (HSI review S5)."""
    if not isinstance(text, str) or not text.strip() or TEXT_BAD.search(text):
        raise Refused("bad_text", "prompt text must be non-empty, with no control characters "
                                  "other than newline and tab")
    if text.lstrip().startswith("!"):     # Claude Code runs a prompt that starts with ! in bash
        raise Refused("bad_text", "prompt text must not start with !: Claude Code would run it "
                                  "as a shell command")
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
