"""What the hooks know about the session, all fixed when the worker is started.

Nothing the agent can write decides (review B1): authority, the records folder, the staging
folder, the paid-build list and the approvals folder come from the hook's own arguments, which
the adapter writes into the per-worker settings at spawn (settings.py). The hook never reads
`.flowbook/config.toml`. A missing argument falls back to the spec defaults (§6.4), which deny
every action outside the worktree to agents.
"""

import json
import os
import site
import subprocess
import sys
import sysconfig
import time
from dataclasses import dataclass, field

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # .../flowbook
PACKAGE_PARENT = os.path.dirname(PACKAGE_DIR)
DEFAULT_AUTHORITY = {"commit": "human", "push": "human", "open_change_request": "human",
                     "post": "outbox", "paid_build": "approval"}
STATUS_TIMEOUT_S = 10

_BOOT = ("import sys; sys.path.append({!r}); from flowbook.cli import main; "
         "sys.exit(main(sys.argv[1:]))")


@dataclass
class HookContext:
    root: str                      # the project's main checkout
    records: str                   # absolute records folder
    staging: str                   # absolute staging folder of the home worktree
    authority: dict
    task: str = None               # the task that owns this worker's worktree
    worktrees: list = field(default_factory=list)
    status_reader: object = None   # task id -> dict from `flowbook task status <id> --json`
    paid_builds: list = field(default_factory=list)   # H2 command patterns (fnmatch)
    approvals: str = None          # H2 approval files; default <root>/.flowbook/approvals
    settings_file: str = None      # this worker's settings file, if it has one
    protect: list = None           # [(path, what)]; default: default_protect(...)
    notes: list = field(default_factory=list)

    def __post_init__(self):
        self.authority = dict(DEFAULT_AUTHORITY, **(self.authority or {}))
        if self.approvals is None:
            self.approvals = os.path.join(self.root, ".flowbook", "approvals")
        if self.protect is None:
            self.protect = default_protect(self)


def default_protect(ctx):
    """Protected trees: agents may read them, never write them (rule_paths.py)."""
    home = os.path.expanduser("~")
    out = [(os.path.join(ctx.root, ".flowbook"), "the project's .flowbook folder (config, "
                                                 "records, approvals)"),
           (ctx.records, "the records folder"), (ctx.approvals, "the approvals folder"),
           (PACKAGE_DIR, "the Flowbook programs, hooks included"),
           (os.path.join(home, ".gitconfig"), "your git config"),
           (os.path.join(home, ".config", "git"), "your git config"),
           (os.path.join(home, ".claude"), "Claude Code's user folder")]
    if ctx.settings_file:
        out.append((ctx.settings_file, "this worker's hook settings"))
    for name in HOME_FILES:
        out.append((os.path.join(home, *name.split("/")),
                    "a file in your home folder that later programs run or trust"))
    for p in _python_places():
        out.append((p, "the Python this hook runs on"))
    for p in {sysconfig.get_paths().get("purelib"), sysconfig.get_paths().get("platlib"),
              _user_site()}:
        if p:
            out.append((p, "Python's package folder (code there runs at start)"))
    return out


# Read by every new shell, by ssh, by launchd at login, or by Claude Code (NS2, NN7).
HOME_FILES = (".zshenv", ".zshrc", ".zprofile", ".zlogin", ".zlogout", ".bashrc", ".bash_profile",
              ".bash_login", ".bash_logout", ".profile", ".ssh", ".claude.json",
              "Library/LaunchAgents")


def _python_places():
    """The interpreter and its standard library (NS1)."""
    paths = sysconfig.get_paths()
    out = {paths.get("stdlib"), paths.get("platstdlib"), sys.executable,
           os.path.realpath(sys.executable)}
    if sys.base_prefix not in ("/", "/usr", "/usr/local"):
        out.add(sys.base_prefix)
    return sorted(p for p in out if p)


def _user_site():
    try:
        return site.getusersitepackages()
    except Exception:              # noqa: BLE001
        return None


def status_reader_for(root, deadline=None):
    """The status read of spec §8.8, as a function. Raises on any failure or timeout."""
    def read(task):
        left = STATUS_TIMEOUT_S if deadline is None else min(STATUS_TIMEOUT_S,
                                                             deadline - time.monotonic())
        if left <= 0.5:
            raise TimeoutError("no time left for the status read")
        proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", _BOOT.format(PACKAGE_PARENT),
                               "task", "status", task, "--json"], cwd=root, capture_output=True,
                              text=True, timeout=left)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}")
        return json.loads(proc.stdout)
    return read


def _git_top(cwd):
    try:
        p = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def from_args(args, event, deadline=None):
    cwd = event.get("cwd") or os.getcwd()
    worktrees = [os.path.abspath(w) for w in (args.worktree or [])] or \
        [_git_top(cwd) or os.path.abspath(cwd)]
    root = os.path.abspath(args.project) if args.project else worktrees[0]
    authority = {}
    for kv in args.authority or []:
        k, _, v = kv.partition("=")
        if k in DEFAULT_AUTHORITY and v in ("human", "outbox", "approval", "agent"):
            authority[k] = v
        else:
            raise ValueError(f"bad --authority {kv!r}")
    records = os.path.abspath(args.records) if args.records else \
        os.path.join(root, ".flowbook", "records")
    staging = os.path.abspath(args.staging) if args.staging else \
        os.path.join(worktrees[0], ".flowbook", "staging")
    return HookContext(root=root, records=records, staging=staging, authority=authority,
                       task=args.task, worktrees=worktrees,
                       status_reader=status_reader_for(root, deadline),
                       paid_builds=list(args.paid_build or []),
                       approvals=os.path.abspath(args.approvals) if args.approvals else None,
                       settings_file=args.settings_file)
