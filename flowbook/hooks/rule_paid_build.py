"""H2: one-use human approval for paid builds (spec §6.4 `paid_build`, decision M2-6).

- The project's paid-build commands are patterns in the hook settings, fixed at spawn
  (`--paid-build 'make deploy*'`): a program and the words that make it a paid build. The path
  of the program, other options, `NAME=value` words and a shell in front (`bash ./deploy.sh`) do
  not matter; arguments the hook cannot read (a variable, a glob, xargs) are a deny.
  No patterns: H2 does nothing.
- Authority `agent`: paid builds run. `human`: always denied. `approval` (the default): a run
  needs an approval file.
- The human approves one run by writing a JSON file in the approvals folder (default
  `<project>/.flowbook/approvals/`, which agents cannot write; rule_paths.py):
  `{"task": "T7", "command": "make deploy ENV=staging"}`. It must name this worker's task and the
  exact command text the agent runs. It expires 30 minutes after it was written (its mtime).
- The hook deletes the file when it lets the run through, so it is used once. If it cannot
  delete it, the run is denied.

This rule runs last, so an approval is used only for a call every other rule allows.
"""

import fnmatch
import json
import os
import time

from . import shell

TTL_S = 30 * 60
MAX_FILE = 64 << 10


SAME = {"gmake": "make"}
GLOB = set("*?[")


def _base(word):
    b = os.path.basename(word).casefold()      # macOS runs `MAKE` too
    return SAME.get(b, b)


def _plain(word):
    """Not an option and not `NAME=value`: a word that can name what to build."""
    return not word.startswith("-") and not shell.ASSIGN.match(word)


def _match(argv, dynamic, unsure, pattern):
    """True | False | None (cannot tell). The program is compared by its base name; every other
    word of the pattern must match some argument, in any order, whatever options stand between
    (`make -C . deploy`, `make ENV=prod deploy`)."""
    words = pattern.split()
    text = " ".join(argv)
    if fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(text, pattern + " *"):
        return True
    if not words or not argv or not fnmatch.fnmatchcase(_base(argv[0]), _base(words[0])):
        return False
    need = [w.casefold() for w in words[1:] if w != "*"]
    if all(any(fnmatch.fnmatchcase(a.casefold(), w) for a in argv[1:]) for w in need):
        return True
    if unsure or any(_plain(a) and (d or GLOB & set(a)) for a, d in zip(argv[1:], dynamic[1:])):
        return None
    return False


def _commands(parsed):
    """(argv, dynamic, arguments added at run time) of everything that runs, a script given to a
    shell or interpreter or to `source` included."""
    for c in parsed.cmds:
        if not c.argv or c.prog_dynamic:
            continue
        yield c.argv, c.dynamic, c.xargs
        if c.prog in shell.SHELLS or shell.INTERPRETERS.match(c.prog):
            for i in range(1, len(c.argv)):
                if not c.argv[i].startswith(("-", "+")):
                    yield c.argv[i:], c.dynamic[i:], c.xargs
                    break
    for argv in parsed.sourced:
        yield argv, [False] * len(argv), False


def _approval(ctx, command, now):
    """Path of a valid approval file for this task and exact command, or None."""
    try:
        names = sorted(os.listdir(ctx.approvals))
    except OSError:
        return None
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(ctx.approvals, name)
        try:
            st = os.lstat(path)
            if not os.path.isfile(path) or os.path.islink(path) or st.st_size > MAX_FILE:
                continue
            if now - st.st_mtime > TTL_S or st.st_mtime - now > 60:
                continue
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("task") == ctx.task and \
                data.get("command") == command:
            return path
    return None


def check(call, ctx):
    if not ctx.paid_builds or call.parsed is None:
        return None
    hits = []
    for argv, dynamic, unsure in _commands(call.parsed):
        found = [_match(argv, dynamic, unsure, p) for p in ctx.paid_builds]
        if any(f is not False for f in found):
            hits.append((argv, any(dynamic[1:]) or unsure or True not in found))
    if not hits:
        return None
    mode = ctx.authority.get("paid_build")
    if mode == "agent":
        return None
    unclear = next((argv for argv, u in hits if u), None)
    if unclear is not None:
        return (f"Flowbook hook H2: `{' '.join(unclear)}` may be a paid build, and its arguments "
                "are built at run time; denied. Write the command out in full.")
    what = f"`{' '.join(hits[0][0])}` is a paid build"
    if mode != "approval":
        return f"Flowbook hook H2: {what}; paid builds are human-only here (authority {mode!r})."
    command = (call.input.get("command") or "").strip()
    path = _approval(ctx, command, time.time())
    if path is None:
        return (f"Flowbook hook H2: {what} and needs a one-use human approval. Ask the manager: "
                f"the human writes {ctx.approvals}/<name>.json with "
                f'{{"task": "{ctx.task}", "command": {json.dumps(command)}}} '
                "(valid 30 minutes, used once), then run the exact same command.")
    try:
        os.remove(path)
    except OSError as e:
        return f"Flowbook hook H2: the approval could not be used up ({e}); denied."
    return None
