"""Protected paths: agents may read them, never write them outside `flowbook`.

The protected trees are fixed at spawn (context.default_protect): the project's whole
`.flowbook` folder except the staging folder (config, records, approvals), the Flowbook programs,
the worker's settings file, the user's git config, Claude Code's user folder and Python's package
folders. Any `.git` folder and any `.claude/settings*.json` are protected by name.

Paths are compared by identity (review B3): after resolving links, folded to lower case on macOS
(its disks ignore case), and by inode for the parts that exist. A write whose target the reader
cannot pin down (a variable, a glob with no match, a relative path after an unknown `cd`) is
denied with the plain form to use (review S4).
"""

import glob
import os
import sys

from . import readonly, rule_trees

FOLD = sys.platform == "darwin"
CLI_NAMES = {"flowbook", "wf"}
EDIT_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
              "NotebookEdit": "notebook_path"}
PATH_FIELDS = set(EDIT_TOOLS.values())
# Tools that never write a file; every other tool's path-like inputs are checked (review N3).
READ_TOOLS = {"Read", "Glob", "Grep", "LS", "NotebookRead", "WebFetch", "WebSearch", "TodoWrite",
              "Task", "Agent", "ToolSearch", "AskUserQuestion", "Skill", "ExitPlanMode",
              "EnterPlanMode", "SendMessage", "ListAgents", "TaskOutput", "KillShell",
              "BashOutput", "TaskStop", "TaskGet", "TaskList"}
CONTENT_KEYS = {"content", "new_string", "old_string", "new_source", "description", "prompt",
                "query", "pattern", "url", "command", "cell_type", "edit_mode", "replace_all"}
FILE_WRITERS = {"rm", "mv", "cp", "ln", "tee", "touch", "truncate", "dd", "sed", "perl", "chmod",
                "chown", "chflags", "chgrp", "install", "rsync", "tar", "unzip", "gunzip",
                "mkdir", "rmdir", "patch", "find", "shred", "xattr", "ditto", "unlink", "rename",
                "split", "csplit", "curl", "wget", "sort", "uniq", "zip", "gzip", "bzip2", "xz",
                "gcp", "gmv"} | rule_trees.EXTRACT
RECURSIVE = {"rm": ("-r", "-R", "-rf", "-fr", "-Rf", "-fR", "--recursive"),
             "chmod": ("-R",), "chown": ("-R",), "rsync": ("--delete",)}
GLOB_CHARS = set("*?[")
# `find` may delete these anywhere: caches, never Flowbook's or git's own files (NN2).
CACHES = {"*.pyc", "*.pyo", "*.py[co]", "__pycache__", ".pytest_cache", ".mypy_cache",
          ".ruff_cache", ".DS_Store"}
FIND_TESTS = {"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex",
              "-iregex", "-newer"}
# They run a command later, outside any call the hook sees (NS2). Value: the words that only list.
SCHEDULERS = {"crontab": {"-l"}, "at": {"-l"}, "batch": set(), "atq": None,
              "launchctl": {"list", "print", "help", "version", "blame"}}


def _fold(p):
    return p.casefold() if FOLD else p


def _abs(path, cwd):
    p = os.path.expanduser(path)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))


def _within(p, root):
    p, root = _fold(p), _fold(root.rstrip(os.sep))
    return p == root or p.startswith(root + os.sep)


def _ident(path):
    try:
        st = os.stat(path)
        return st.st_dev, st.st_ino
    except OSError:
        return None


class Guard:
    def __init__(self, ctx):
        self.ctx = ctx
        self.roots = []
        for path, what in ctx.protect:
            a = os.path.abspath(os.path.expanduser(path))
            self.roots.append((a, os.path.realpath(a), _ident(a), what))
        s = os.path.abspath(ctx.staging)
        self.staging = (s, os.path.realpath(s), _ident(s))
        self.records = os.path.realpath(ctx.records)

    def _ancestors(self, real):
        """(dev, ino) of each existing part of `real`, deepest first."""
        out, p = [], real
        while True:
            i = _ident(p)
            if i:
                out.append(i)
            up = os.path.dirname(p)
            if up == p:
                return out
            p = up

    def _in(self, a, real, ids, root):
        ra, rr, rid = root[0], root[1], root[2]
        return _within(a, ra) or _within(real, rr) or (rid is not None and rid in ids)

    def kind(self, path, cwd, git_internal=True):
        """What protected place `path` is in, or None. Records are marked "records"."""
        a = _abs(path, cwd)
        real = os.path.realpath(a)
        for p in (a, real):
            parts = [_fold(x) for x in p.split(os.sep)]
            if git_internal and ".git" in parts:
                return "a .git folder"
            if len(parts) >= 2 and parts[-2] == ".claude" and parts[-1].startswith("settings") \
                    and parts[-1].endswith(".json"):
                return "a Claude Code settings file"
        ids = set(self._ancestors(real))
        if self._in(a, real, ids, self.staging):
            return None
        for root in self.roots:
            if self._in(a, real, ids, root):
                if _within(real, self.records) or _within(a, self.ctx.records):
                    return "records"
                return root[3]
        return None

    def holds_protected(self, path, cwd, git_internal=True):
        """True when `path` is a folder that contains a protected place (for rm -r, find, tar),
        whether or not that place exists yet. `git_internal`: a repo's `.git` counts too."""
        real = os.path.realpath(_abs(path, cwd))
        if any(_within(rr, real) for _, rr, _, _ in self.roots):
            return True
        return git_internal and (os.path.isdir(os.path.join(real, ".git")) or os.path.isfile(
            os.path.join(real, ".git")))


def _deny(kind, what, instead=""):
    why = ("Only `flowbook` writes there (spec §2.2)." if kind == "records"
           else "Agents may read it but never change it.")
    return f"Flowbook hook: {what} writes into a protected place ({kind}); denied. {why} {instead}".strip()


def _unsure(what, instead):
    return f"Flowbook hook: {what}, so the hook cannot tell what it writes; denied. {instead}"


def _path_strings(value, key=""):
    if isinstance(value, str):
        if key not in CONTENT_KEYS and value and (os.sep in value or value.startswith(("~", "."))):
            yield value
        elif value and key in PATH_FIELDS:         # a bare name: `app.py` (NS10)
            yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _path_strings(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from _path_strings(v, key)


def tool_paths(call):
    """Paths a non-shell tool may write, or None when the tool only reads."""
    if call.mcp or call.tool in READ_TOOLS or call.parsed is not None:
        return None
    return list(_path_strings(call.input))


def check(call, ctx):
    guard = Guard(ctx)
    paths = tool_paths(call)
    if paths is not None:
        for path in paths:
            kind = guard.kind(path, call.cwd)
            if kind:
                return _deny(kind, f"`{call.tool}` on {path}")
        return None
    p = call.parsed
    if p is None:
        return None
    cwd, known = call.cwd, True
    for c in p.cmds:
        for op, target, dyn in c.redirects:
            if op not in readonly.WRITE_REDIRECTS or target in readonly.SAFE_SINKS:
                continue
            r = _judge_target(guard, target, dyn, cwd, known, f"a redirect to {target}", False)
            if r:
                return r
        if not c.argv:
            continue
        if c.prog in ("cd", "pushd", "popd") and not c.prog_dynamic:
            cwd, known = _cd(c, cwd, known)
            continue
        if c.prog_dynamic or readonly.is_read_only(c):
            continue
        r = _judge_args(guard, c, cwd, known) or _judge_trees(guard, c, cwd, known)
        if r:
            return r
    return None


def _judge_trees(guard, c, cwd, known):
    """Commands that fill a folder with files they do not name (rule_trees.py)."""
    git = c.prog == "git"
    reason = None
    if git:
        cwd, folders, files = rule_trees.git_targets(c, cwd)
    else:
        folders, files, reason = rule_trees.targets(c, cwd)
    what = f"`{' '.join(c.argv[:2] if git else c.argv[:1])}`"
    if reason:
        return f"Flowbook hook: {reason}; denied. {rule_trees.INSTEAD}"
    if c.prog in ("mv", "gmv", "ln"):           # renaming or linking a parent hides the place
        for a in rule_trees._names(c.argv[1:]):
            if guard.holds_protected(a, cwd) and not (a == c.argv[-1] and len(c.argv) > 2):
                return _deny("a folder that holds a protected place", f"{what} of {a}")
    if folders and not known:
        return _unsure(f"{what} writes into a folder changed by `cd` at run time",
                       "Use an absolute path.")
    for f in files:
        kind = guard.kind(f, cwd)
        if kind:
            return _deny(kind, f"{what} to {f}")
    for d in folders:
        if guard.kind(d, cwd) or guard.holds_protected(d, cwd, git_internal=not git):
            return _deny("a folder that holds a protected place",
                         f"{what} takes file names the hook cannot see, into {d}, and",
                         rule_trees.INSTEAD)
    return None


def _cache_cleanup(args):
    """`find ... -name '*.pyc' ... -delete` (or `-exec rm {}`): a plain list of tests that all
    must hold, with a cache name before the one action."""
    if set(args) & {"-o", "-or", ",", "(", ")", "-fprint", "-fprint0", "-fls", "-fprintf"}:
        return False
    named = [i for i, a in enumerate(args[:-1]) if a == "-name" and args[i + 1] in CACHES
             and (i == 0 or args[i - 1] not in ("!", "-not"))]
    acts = [i for i, a in enumerate(args) if a == "-delete" or a in readonly.FIND_EXEC]
    if not named or len(acts) != 1 or named[0] > acts[0]:
        return False
    if args[acts[0]] == "-delete":
        return True
    run = [a for a in args[acts[0] + 1:] if a not in (";", "+")]
    return run[:1] == ["rm"] and all(a == "{}" or a.startswith("-") for a in run[1:])


def _cd(c, cwd, known):
    args = [(a, d) for a, d in zip(c.argv[1:], c.dynamic[1:]) if not a.startswith("-") or a == "-"]
    if c.prog == "popd" or (args and (args[0][1] or args[0][0] == "-")):
        return cwd, False
    target = args[0][0] if args else "~"
    return os.path.realpath(_abs(target, cwd)), known


def _judge_target(guard, target, dyn, cwd, known, what, cli):
    if dyn:
        return _unsure(f"{what} is built at run time", "Write to a literal path.")
    if GLOB_CHARS & set(target):
        # with no match the shell passes the pattern itself, so judge it as written
        targets = glob.glob(_abs(target, cwd), include_hidden=False) or [target]
    else:
        targets = [target]
    if not known and not all(os.path.isabs(os.path.expanduser(t)) for t in targets):
        return _unsure(f"{what} is relative to a folder changed by `cd` at run time",
                       "Use an absolute path.")
    for t in targets:
        kind = guard.kind(t, cwd)
        if kind and not (cli and kind == "records"):
            return _deny(kind, what)
    return None


def _judge_args(guard, c, cwd, known):
    prog, cli = c.prog, c.prog in CLI_NAMES
    lists = SCHEDULERS.get(prog)
    if prog in SCHEDULERS and lists is not None and not (c.argv[1:2] and c.argv[1] in lists):
        return (f"Flowbook hook: `{prog}` runs a command later, where no hook sees it; denied. "
                "Run the command now, or ask the manager.")
    writer = prog in FILE_WRITERS
    recursive = prog in RECURSIVE and any(a in RECURSIVE[prog] for a in c.argv[1:])
    if prog in ("find", "fd"):
        recursive = not _cache_cleanup(c.argv[1:])     # here only when it deletes or runs a writing command
    if writer and c.xargs and "xargs" in c.origin:
        return _unsure(f"`{prog}` gets its paths from xargs at run time",
                       "Name the files literally.")
    for before, arg, dyn in zip(c.argv, c.argv[1:], c.dynamic[1:]):
        if prog == "find" and before in FIND_TESTS:
            continue                 # `-name x`, `-path y`: a pattern to compare, not a target
        if dyn:
            if writer:
                return _unsure(f"`{prog}` gets a path built at run time ({arg})",
                               "Write the path literally.")
            continue
        for cand in (arg, arg.split("=", 1)[1] if "=" in arg else None):
            if not cand or (cand.startswith("-") and cand is arg):
                continue
            if GLOB_CHARS & set(cand) and not writer:
                continue
            r = _judge_target(guard, cand, False, cwd, known or not writer, f"`{prog}` with {arg}",
                              cli)
            if r:
                return r
            if recursive and guard.holds_protected(cand, cwd):
                return _deny("a folder that holds a protected place",
                             f"`{prog}` on {arg} (recursive)",
                             "Name the files to change, not a folder above protected ones.")
    return None
