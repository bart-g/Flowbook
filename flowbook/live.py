"""`flowbook check --live`: compare the task records with what really runs (spec §8.7, T15).

Inputs, all read only: the folded records, the backend's live view (the `live_view` function of
the one backend adapter that offers it) and `git worktree list` of each repo the records name.
It reports differences and fixes nothing: no event, no file, no backend call that changes state.

Records are keyed by agent name (the task's worker) plus worktree path, never by pane id: a pane
moved to another workspace gets a new id. A missing agent name means the agent exited or crashed.
A live worker is wrong only on a closed task (§8.6: the manager stops it after a cancel or close);
in every open state it may wait for its next stage, since sessions continue by default (§5).

Exit codes: 0 all checked and clean (warnings allowed), 1 a mismatch, 2 could not check,
3 no mismatch, but a check that should have run could not be done (SKIP). Without `--events` the two
release checks were not asked for: one NOTE line, no effect on the exit code.
"""

from __future__ import annotations

import datetime
import importlib
import os
import pkgutil
import subprocess
from collections import namedtuple
from pathlib import Path

from flowbook import adapters, board, config
from flowbook import records as R
from flowbook.config import Problem
from flowbook.showtext import show

ACTIVE = ("running", "blocked")          # a stage attempt is open: its agent must be alive
GIT_TIMEOUT_S = 20
Report = namedtuple("Report", "lines problems skipped")


# ---------------------------------------------------------------- inputs


def find_view():
    """The `live_view` of the one non-fake backend adapter that offers it."""
    found = []
    for m in sorted(pkgutil.iter_modules(adapters.__path__), key=lambda m: m.name):
        if m.name.endswith("_fake"):
            continue
        fn = getattr(importlib.import_module(f"{adapters.__name__}.{m.name}"), "live_view", None)
        if callable(fn):
            found.append(fn)
    if len(found) != 1:
        raise adapters.Unavailable(f"{len(found)} backend adapters offer a live view; need one")
    return found[0]


def _real(path):
    """One spelling per folder: links resolved and, where the disk ignores case, each name as the
    disk spells it. The part of a path that no longer exists stays as given."""
    if not path:
        return None
    path = os.path.realpath(path)
    out = os.sep
    for name in path.split(os.sep)[1:]:
        here = os.path.join(out, name)
        try:
            names = os.listdir(out)
            if name not in names:
                name = next((n for n in names if n.casefold() == name.casefold()
                             and os.path.samefile(os.path.join(out, n), here)), name)
        except OSError:
            pass        # gone or unreadable: keep the spelling
        out = os.path.join(out, name)
    return out


def _within(path, root):
    return bool(path and root) and (path == root or path.startswith(root.rstrip(os.sep) + os.sep))


def _epoch(ts):
    return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc).timestamp()


def load_tasks(project, cfg):
    """One dict per task, from the folded records. Reads only (board.entry never writes). A record
    that cannot be read has an `error` and nothing else: `flowbook check` C1 to C3 says why."""
    rec = R.Records(R.settings(cfg, str(project)))
    tasks = []
    for e in board.load(rec):
        if e.st is None:
            tasks.append({"task": e.task, "error": e.error})
            continue
        st, run = e.st, e.st.get("running") or {}
        started = None
        if st["state"] in ACTIVE:
            started = next(_epoch(ev["ts"]) for ev in reversed(rec.read(e.task))
                           if ev["type"] == "stage.started")
        tasks.append({
            "task": e.task, "state": st["state"], "resolution": st.get("resolution"),
            "worker": st.get("worker"), "stage": run.get("stage") or st.get("cursor_stage"),
            "attempt": run.get("attempt"), "started": started,
            "worktrees": [_real(r.get("worktree")) for r in st.get("repos") or []],
            "repos": [_real(r.get("path")) for r in st.get("repos") or []],
        })
    return tasks


def git_worktrees(repo):
    """[(path, branch)] from `git worktree list`, the main checkout first; a str says why not."""
    try:
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", repo, "worktree", "list",
                            "--porcelain"], capture_output=True, text=True, env=R.git_env(),
                           timeout=GIT_TIMEOUT_S)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return str(e)
    if r.returncode:
        return r.stderr.strip() or f"git exit {r.returncode}"
    out = []
    for line in r.stdout.splitlines():
        if line.startswith("worktree "):
            out.append([_real(line[len("worktree "):]), None])
        elif line.startswith("branch ") and out:
            out[-1][1] = line[len("branch "):].removeprefix("refs/heads/")
    return [tuple(w) for w in out]


def collect(project, cfg, view_fn, events_path=None):
    """Gather the three inputs, then compare them."""
    tasks = load_tasks(project, cfg)
    repos = sorted({r for t in tasks for r in t.get("repos", ()) if r})
    view = view_fn(repos, events_path)
    return reconcile(tasks, view, {r: git_worktrees(r) for r in repos})


# ---------------------------------------------------------------- the comparison


def reconcile(tasks, view, gits):
    """(tasks, live view, git worktrees per repo) -> Report(state lines, problems, skip lines).
    Looks at the disk only to see whether a folder exists and how its path is spelled."""
    problems, lines, skipped = [], [], []

    def bad(code, task, msg, severity="error"):
        problems.append(Problem(f"live.{code}", f"tasks/{task}" if task else "live", msg, severity))

    def skip(code, where, why):
        skipped.append(f"SKIP live.{code} {where}: {why}")

    for t in tasks:
        if "error" in t:
            skip("task", f"tasks/{t['task']}", f"its record cannot be read ({t['error']}); its agent "
                 "and worktree may show as unknown")
    tasks = [t for t in tasks if "error" not in t]
    open_tasks = [t for t in tasks if t["state"] != "closed"]
    active = [t for t in open_tasks if t["state"] in ACTIVE]
    agents = [dict(a, path=_real(a["path"]), name=a["name"] or "(unnamed)") for a in view["agents"]]
    released = view["released"]
    ws_path = {ws: _real(p) for ws, p in view["workspaces"].items()}
    open_ws = {_real(w["path"]): w["workspace"] for trees in view["worktrees"].values() for w in trees}
    listed = {r: {p for p, _ in trees} for r, trees in gits.items() if not isinstance(trees, str)}
    linked = {p: b for trees in gits.values() if not isinstance(trees, str) for p, b in trees[1:]}
    task_wts = {w for t in tasks for w in t["worktrees"] if w}
    folders = task_wts | set(linked) | {r for t in tasks for r in t["repos"] if r}
    for a in agents:        # the innermost project folder it runs in; None: not this project's
        a["home"] = max((f for f in folders if _within(a["path"], f)), key=len, default=None)
    waited_for = {t["worker"] for t in active}
    in_scope = [a for a in agents if a["home"] in task_wts | set(linked)
                or a["home"] and a["name"] in waited_for]

    def owner(a):
        """The task an agent belongs to by name plus worktree path, open tasks first, or None."""
        return next((t for t in sorted(tasks, key=lambda t: t["state"] == "closed")
                     if t["worker"] == a["name"] and a["home"] in t["worktrees"]), None)

    owned = {id(a): owner(a) for a in in_scope}
    explained, untimed = set(), 0
    for t in tasks:
        tid = t["task"]
        named = next((a for a in in_scope if owned[id(a)] is t), None)
        if t["state"] == "closed":
            lines.append(f"TASK {tid} closed ({t['resolution']})")
            if named:
                bad("agent_not_running", tid, f"agent {named['name']} is still {named['state']} in "
                    f"pane {named['pane']}, but the task is closed ({t['resolution']}); check that "
                    "it holds no unsaved work, then stop it")
            continue
        wss = [open_ws.get(w) for w in t["worktrees"]]
        agent_txt = (f"agent {named['name']} {named['state']} in {named['pane']}" if named
                     else f"agent {t['worker']} gone" if t in active else "no agent now")
        where = (f"stage {t['stage']} attempt {t['attempt']}" if t["attempt"]
                 else f"next stage {t['stage']}")
        lines.append(f"TASK {tid} {t['state']} · {where} · "
                     f"worker {t['worker']} · {agent_txt} · worktree "
                     + ", ".join(f"{w} (workspace {ws or 'none'})" for w, ws in zip(t["worktrees"], wss)))
        for w, repo in zip(t["worktrees"], t["repos"]):
            # git still lists a folder that was deleted by hand, so look at the disk as well
            if not os.path.isdir(w or "") or (repo in listed and w not in listed[repo]):
                bad("task_no_worktree", tid, f"worktree {w} is missing on disk or in `git worktree "
                    "list`; check whether the work was saved, then restore it or ask for a cancel")
        if t["state"] in ACTIVE:
            if named is None and any(a["name"] == t["worker"] and not a["path"] for a in agents):
                skip("no_agent", f"tasks/{tid}", f"the backend gives no folder for agent {t['worker']}")
            elif named is None:
                bad("no_agent", tid, f"{t['state']} at stage {t['stage']} attempt {t['attempt']}, "
                    f"but no agent {t['worker']} runs in its worktree: it exited or crashed; read "
                    f"its screen and last handoff, then run `flowbook stage abort {tid} --reason "
                    "<why>` and start a new attempt")
                for a in in_scope:
                    if a["name"] == t["worker"] and owned[id(a)] is None:
                        explained.add(id(a))
                        bad("agent_elsewhere", tid, f"agent {a['name']} runs in {a['path']} (pane "
                            f"{a['pane']}), not in the task's worktree; stop it, or check who "
                            "moved it")
            for r in released or []:
                if ws_path.get(r["workspace"]) not in t["worktrees"]:
                    continue
                if r["at"] is None:
                    untimed += 1
                elif r["at"] >= t["started"]:       # an older one belongs to an earlier attempt
                    bad("released_running", tid, f"an agent left pane {r['pane']} after this "
                        "attempt started (exit and crash look the same); read the screen and the "
                        "last handoff before you abort the attempt")
            for w, ws in zip(t["worktrees"], wss):
                if w in open_ws and ws is None:
                    bad("no_workspace", tid, f"worktree {w} has no open workspace while the task "
                        "is running; check the backend, then abort and start a new attempt")
        here = [a for a in in_scope if a["home"] in t["worktrees"]]
        if len(here) > 1:
            explained.update(id(a) for a in here)
            bad("two_agents", tid, f"{len(here)} agents run in the task's worktree: "
                + ", ".join(f"{a['name']} ({a['pane']})" for a in here)
                + f"; stop every one but {t['worker']}")
    released_panes = {r["pane"] for r in released or []}
    for a in in_scope:
        if owned[id(a)] is None and id(a) not in explained:
            bad("agent_unknown", None, f"agent {a['name']} in pane {a['pane']} at {a['path']} "
                "runs no task in the records; ask who started it before you stop it",
                "error" if a["home"] in task_wts else "warning")
        if a["pane"] in released_panes:
            bad("reused_pane", (owned[id(a)] or {}).get("task"), f"agent {a['name']} runs in "
                f"pane {a['pane']}, whose last agent exited or was killed; dialogs there can read "
                "idle (T02), so stop it and start the agent in a new pane")
    for p, branch in sorted(linked.items()):
        if p not in task_wts:
            bad("worktree_no_task", None, f"worktree {p} (branch {branch}) belongs to no task; "
                "check that it holds no work, then a human may remove it", "warning")
    open_dirs = {p for p, ws in open_ws.items() if ws} | set(ws_path.values())
    if active and (len(active) > 1 or not agents) \
            and not any(owned[id(a)] is t for a in in_scope for t in active) \
            and any(w in open_dirs for t in active for w in t["worktrees"]):
        bad("agents_all_gone", None, f"none of the {len(active)} running task(s) has an agent, but "
            "their workspaces are still open: probably the backend restarted (layout and ids "
            "survive that, agents do not), or each agent ended on its own; start a new attempt "
            "for each")
    for repo, err in sorted(view["worktree_errors"].items()):
        skip("no_workspace", repo, f"the backend could not list its worktrees: {err}")
    for repo, trees in sorted(gits.items()):
        if isinstance(trees, str):
            skip("worktree_no_task", repo, f"`git worktree list` failed: {trees}")
    if released is None:
        lines.append("NOTE live.released_running, live.reused_pane: not checked: no --events file")
    elif untimed:
        skip("released_running", "live", f"{untimed} release event(s) have no time, so they cannot "
             "be compared with the start of the attempt")
    errors = sum(p.severity == "error" for p in problems)
    lines.append(f"live: {view['backend']}; {len(tasks)} task(s), {len(in_scope)} agent(s) in this "
                 f"project, {errors} mismatch(es), {len(problems) - errors} warning(s), "
                 f"{len(skipped)} check(s) skipped; nothing was changed")
    return Report(lines, problems, skipped)


# ---------------------------------------------------------------- the command


def main(project: Path, events_path=None, quiet=False) -> int:
    """Print the live state and the mismatches; `quiet` leaves out the state, never a skip."""
    def failed(code, why):
        print(show(f"ERROR live.{code} live: {why}; nothing was checked against the live sessions"))
        return 2

    cfg, _ = config.validate_project(project)
    if cfg is None:
        return failed("config", "the config cannot be read")
    try:
        report = collect(project, cfg, find_view(), events_path)
    except adapters.Unavailable as e:
        return failed("backend", e)
    except (OSError, ValueError) as e:
        return failed("events" if events_path else "failed", e)
    except Exception as e:      # one line for a person, never a traceback
        return failed("failed", f"{type(e).__name__}: {e}")
    for line in [*report.problems, *report.skipped, *([] if quiet else report.lines)]:
        print(show(line))
    if any(p.severity == "error" for p in report.problems):
        return 1
    return 3 if report.skipped else 0
