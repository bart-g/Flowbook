"""Raise triggers (spec §6.3): a named signal an agent reports, or a sensitive path changed between
the task `base` and the new stamp. A raise from a trigger is written by the CLI with `trigger` set;
a trigger never lowers. Owned by T07.
"""

import re
import subprocess

from . import events as E
from . import machine as M
from . import records as R
from .machine import Refused


def _glob_re(pattern):
    """`**` is any number of folders, `*` and `?` stay inside one folder."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:[^/]+/)*", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def glob_match(pattern, path):
    return bool(_glob_re(pattern).match(path))


def changed_paths(repo, tree):
    """`git diff --name-only <base> <stamp tree>` for one repo (§6.3). `--no-renames`: a rename
    lists the old and the new path, so moving a file out of a sensitive folder still matches,
    whatever the user's `diff.renames` setting (review S1)."""
    proc = subprocess.run(["git", "-C", repo["worktree"], "diff", "--no-renames", "--name-only",
                           "-z", repo["base"], tree], capture_output=True, env=R.git_env())
    if proc.returncode != 0:
        raise Refused(f"repo {repo['id']}: cannot list changed paths for the raise triggers: "
                      f"{proc.stderr.decode(errors='replace').strip()}")
    return [p for p in proc.stdout.decode("utf-8", errors="replace").split("\0") if p]


def _split(glob):
    """`<repo id>:<glob>` applies to one repo only (§6.3)."""
    head, sep, rest = glob.partition(":")
    if sep and M.REPO_ID.match(head):
        return head, rest
    return None, glob


def path_raise(cfg, st, stamp, changed=changed_paths):
    """At `stage.done`: the `level.raised` event (CLI) for the highest path trigger that fires
    above the current level, or None."""
    names = M.level_names(cfg)
    if names is None or st.get("level") not in (names or []):
        return None
    cur = names.index(st["level"])
    cache, best = {}, None
    for trig in cfg.get("raise_triggers") or []:
        if not isinstance(trig, dict) or "paths" not in trig or trig.get("min_level") not in names:
            continue
        want = names.index(trig["min_level"])
        if want <= cur or (best and want <= best[0]):
            continue
        matched = []
        for repo in st["repos"]:
            tree = (stamp or {}).get(repo["id"])
            if tree is None:
                continue
            for glob in trig["paths"]:
                only, g = _split(glob)
                if only is not None and only != repo["id"]:
                    continue
                if repo["id"] not in cache:
                    cache[repo["id"]] = changed(repo, tree)
                matched += [p for p in cache[repo["id"]] if glob_match(g, p)]
        if matched:
            best = (want, trig, sorted(set(matched)))
    if best is None:
        return None
    want, trig, matched = best
    return {"type": "level.raised", "actor": dict(E.CLI_ACTOR), "channel": "agent", "data": {
        "from": st["level"], "to": names[want],
        "reason": f"path trigger: {matched[0]} matches {', '.join(trig['paths'])}",
        "trigger": {"paths": list(trig["paths"]), "min_level": trig["min_level"],
                    "matched": matched[:5]}}}


def signal_raise(cfg, st, signal, reporter):
    """`record raise --signal <name>`: the `level.raised` event (CLI, `trigger` set). A string
    trigger raises one level; `{signal, min_level}` raises to `min_level` if lower."""
    names = M.level_names(cfg)
    if names is None:
        raise Refused("this project has no levels")
    trigs = cfg.get("raise_triggers") or []
    known = [t if isinstance(t, str) else t.get("signal") for t in trigs
             if isinstance(t, str) or (isinstance(t, dict) and "signal" in t)]
    if signal not in known:
        raise Refused(f"unknown signal {signal!r}; the config knows: {', '.join(known) or 'none'}")
    cur = names.index(st["level"])
    target = None
    for t in trigs:
        if t == signal and cur + 1 < len(names):
            target = max(target or 0, cur + 1)
        elif isinstance(t, dict) and t.get("signal") == signal and t.get("min_level") in names:
            want = names.index(t["min_level"])
            if want > cur:
                target = max(target or 0, want)
    if target is None:
        raise Refused(f"signal {signal} raises nothing: {st['level']} is the top level or "
                      "already at or above the trigger's min_level")
    return {"type": "level.raised", "actor": dict(E.CLI_ACTOR), "channel": "agent", "data": {
        "from": st["level"], "to": names[target],
        "reason": f"signal {signal} reported by {reporter['kind']}:{reporter['id']}",
        "trigger": {"signal": signal}}}
