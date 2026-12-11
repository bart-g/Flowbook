"""The task state machine (spec §8): fold, guards and batch expansion.

`apply` is the one place where an event changes state. It runs in two modes:
- fold mode (`env` is None): replay of recorded events. Structural guards and actor checks run;
  guards that need the live world (stamp, files, live config) do not.
- validate mode (`env` given): a new event. Every guard runs.
`plan` expands the events a command writes into the full batch (§2.3 step 6) and validates it.
"""

import copy
import os
import re

from . import events as E

TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
REPO_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
FULL_ID = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64})\Z")
CLOSED_OK = ("note.added", "lesson.added", "approval.code_issued", "record.repaired",
             "task.reopened")
STAMPED = ("stage.started", "stage.done", "gate.requested", "gate.answered", "task.shipped",
           "evidence.added")


class Refused(Exception):
    """A command refused with a named reason. Nothing was written (except §2.3 step 5 cases)."""


class StaleYes(Refused):
    """§8.2 "Stale yes": the start is refused and the gate is requested again."""

    def __init__(self, gate, stage):
        super().__init__(f"gate {gate}: the worktree changed since the yes; asked again")
        self.gate, self.stage = gate, stage


class Env:
    """Live inputs for validate mode. All callables, so tests can replace them."""

    def __init__(self, config, config_version, stamp_fn, file_sha_fn, base_ok_fn=None):
        self.config, self.config_version = config, config_version
        self._stamp_fn, self.file_sha, self._base_ok = stamp_fn, file_sha_fn, base_ok_fn
        self._stamp = None

    def stamp(self):
        if self._stamp is None:
            self._stamp = self._stamp_fn()
        return self._stamp

    def base_ok(self, repo):
        return self._base_ok(repo) if self._base_ok else True


# ---------------------------------------------------------------- config helpers

def flow_def(cfg, flow_id):
    flow = cfg.get("flows", {}).get(flow_id)
    if flow is None:
        raise Refused(f"flow {flow_id!r} does not exist")
    return flow


def stage_ids(flow):
    return [s["id"] for s in flow["stages"]]


def stage_def(flow, sid):
    for s in flow["stages"]:
        if s["id"] == sid:
            return s
    raise Refused(f"stage {sid!r} is not in the flow")


def gates_of(flow):
    """Normalised gates: the short form "after plan" means {"after": "plan"} (§6.1)."""
    out = {}
    for name, g in (flow.get("gates") or {}).items():
        if isinstance(g, str):
            g = {"after": g.split()[-1]}
        g = dict(g)
        if "requires" not in g:
            after = stage_def(flow, g["after"])
            g["requires"] = [f"{after['id']}:{o['path']}" for o in after.get("outputs", [])
                             if o.get("required")]
        g.setdefault("rebind", True)
        out[name] = g
    return out


def level_names(cfg):
    levels = cfg.get("levels")
    if not levels:
        return None
    names = [k for k in levels if k != "default"]
    if any("rank" in levels[n] for n in names):
        names.sort(key=lambda n: levels[n]["rank"])
    return names


def active_gates(cfg, flow, level):
    gates = gates_of(flow)
    if not cfg.get("levels"):
        return gates
    listed = set(cfg["levels"].get(level, {}).get("gates", []))
    return {k: v for k, v in gates.items() if k in listed}


def checks_of(sdef):
    return list(sdef.get("checks") or [])


# ---------------------------------------------------------------- state

def initial(task):
    return {
        "task": task, "exists": False, "state": None, "resolution": None,
        "title": None, "goal": None, "criteria": [], "output": None, "links": [],
        "parent": None, "follows": None, "flow": None, "flows_prev": [],
        "config_version": None, "level": None, "level_chosen": None, "level_proposed": None, "level_reason": None,
        "raises": [], "repos": [], "worker": None, "session": None,
        "cursor": 0, "cursor_stage": None, "round": 1, "attempts": {}, "running": None,
        "runs": [], "pending": {}, "leaving": [], "answers": [], "yes_since_start": [],
        "evidence": [], "questions": {}, "blocked_on": [], "outbox": {},
        "shipped_stamp": None, "last_stamp": None, "handoffs": [], "notes": [],
        "corrections": [], "lessons": [], "cancel_requested": None, "n": 0, "last": None,
        "closed_ts": None,
    }


def fold(evs, configs):
    """The state after every event. `configs(version)` returns a pinned config snapshot."""
    st = initial(evs[0]["task"] if evs else None)
    for ev in evs:
        E.check_envelope(ev)
        apply(st, ev, configs, None)
    return st


def _idx(flow, sid):
    if sid is None:
        return len(flow["stages"])
    ids = stage_ids(flow)
    if sid not in ids:
        raise Refused(f"stage {sid!r} is not in flow")
    return ids.index(sid)


def _sid(flow, idx):
    return flow["stages"][idx]["id"] if idx < len(flow["stages"]) else None


def _check_actor(st, ev):
    t, actor, ch, data = ev["type"], ev["actor"], ev["channel"], ev.get("data", {})
    allowed = E.CATALOGUE[t]
    kind = actor.get("kind")
    human_only = allowed == ("H",) or (t == "task.closed" and data.get("resolution") == "superseded") \
        or (t == "question.answered" and not data.get("relayed"))
    if kind == "human":
        if ch not in E.HUMAN_CHANNELS:
            raise Refused(f"{t}: a human event needs a human channel (tty or code), not {ch!r}")
        if "H" not in allowed and "any" not in allowed:
            raise Refused(f"{t}: not a human event")
        return
    if human_only:
        raise Refused(f"{t}: human-only; it must come through the human channel")
    if ch != "agent":
        raise Refused(f"{t}: channel {ch!r} is only for a human actor")
    if "any" not in allowed and kind not in allowed:
        raise Refused(f"{t}: actor kind {kind!r} may not write it")
    if t == "question.answered" and kind == "manager" and data.get("relayed") is not True:
        raise Refused("question.answered by the manager must be marked relayed")
    if kind == "worker" and st["exists"] and st["worker"] != actor.get("id"):
        raise Refused(f"task {st['task']} is not assigned to worker {actor.get('id')!r}")


def _check_repos(repos, old=None, env=None):
    if not isinstance(repos, list) or not repos:
        raise Refused("repos[] must list at least the home repo")
    ids = [r.get("id") for r in repos]
    for r in repos:
        if not isinstance(r.get("id"), str) or not REPO_ID.match(r["id"]):
            raise Refused(f"bad repo id {r.get('id')!r}")
        for k in ("path", "worktree", "branch", "target", "base"):
            if not r.get(k):
                raise Refused(f"repo {r['id']}: missing {k}")
        if not isinstance(r["base"], str) or not FULL_ID.match(r["base"]):
            raise Refused(f"repo {r['id']}: base must be a full commit id")
    if len(set(ids)) != len(ids):
        raise Refused("repo ids must be unique")
    if old:
        if ids[0] != old[0]["id"]:
            raise Refused("the home repo stays first and cannot be removed")
    if env is not None:
        before = {r["id"]: r for r in (old or [])}
        for r in repos:
            if before.get(r["id"], {}).get("base") != r["base"] and not env.base_ok(r):
                raise Refused(f"repo {r['id']}: base {r['base']} is not on {r['target']}")


def _leave_gate(st, flow):
    # §8.2: the furthest resume_cursor and the resume_state of the gates *answered*. When every
    # gate was withdrawn and none answered, the withdrawn gates' resume values are used.
    answered = [x for x in st["leaving"] if x[2]] or st["leaving"]
    shipped = any(s == "shipped" for _, s, _ in answered)
    st["cursor"] = max(i for i, _, _ in answered)
    st["state"] = "shipped" if shipped else "ready"
    st["leaving"] = []


def _latest_run(st, stage, round_=None, statuses=("done", "split")):
    for run in reversed(st["runs"]):
        if run["stage"] == stage and run["status"] in statuses \
                and (round_ is None or run["round"] == round_):
            return run
    return None


def judge_require(st, cfg, flow, item, env):
    """One `requires` item at a gate's yes (§4.3): 'pass' or a reason."""
    if ":" in item:
        sid, path = item.split(":", 1)
        run = _latest_run(st, sid)
        if run is None or path not in run["outputs"]:
            return "missing"
        at = next((o.get("at", "stage") for o in stage_def(flow, sid).get("outputs", [])
                   if o["path"] == path), "stage")
        rel = path if at == "task" else f"evidence/{sid}-{run['attempt']}/{path}"
        sha = env.file_sha(rel)
        if sha is None:
            return "missing"
        return "pass" if sha == run["outputs"][path] else "changed"
    latest = _latest_checks(st).get(item)
    if latest is None:
        return "missing"
    if latest["result"] != "pass":
        return latest["result"]
    return "pass" if latest["stamp"] == env.stamp() else "stale"


def _latest_checks(st):
    out = {}
    for e in st["evidence"]:
        if e.get("check") and not e["superseded"]:
            out[e["check"]] = e
    return out


def required_check_failures(st, cfg, env):
    """§6.5 option C: the sets F, R and P. Returns a list like ['lint: stale']."""
    flow = flow_def(cfg, st["flow"])
    close = flow.get("close") or {}
    if "requires" in close:
        f_set = set(close["requires"])
    else:
        f_set = set()
        for s in reversed(flow["stages"]):
            if checks_of(s):
                f_set = set(checks_of(s))
                break
    latest = _latest_checks(st)
    r_set = {e["check"] for e in st["evidence"] if e.get("check") and not e["superseded"]
             and e["round"] == st["round"] and e.get("result") in ("pass", "fail")}
    ran = {r["stage"] for r in st["runs"] if r["status"] in ("done", "split")}
    p_set = {c for s in flow["stages"] if s["id"] in ran for c in checks_of(s)} - f_set - r_set
    out = []
    for c in sorted(f_set | r_set):
        e = latest.get(c)
        if e is None:
            out.append(f"{c}: missing")
        elif e["result"] != "pass":
            out.append(f"{c}: {e['result']}")
        elif e["stamp"] != env.stamp():
            out.append(f"{c}: stale")
    for c in sorted(p_set):
        e = latest.get(c)
        if e is None:
            out.append(f"{c}: missing")
        elif e["result"] != "pass":
            out.append(f"{c}: {e['result']}")
    return out


def final_stamp_failure(st, cfg, env):
    """§6.5 "Final gate": the current stamp must equal the final stamp."""
    flow = flow_def(cfg, st["flow"])
    active = active_gates(cfg, flow, st["level"])
    if not active:
        return None
    name, g = max(active.items(), key=lambda kv: _idx(flow, kv[1]["after"]))
    if not g.get("rebind", True):
        return None
    yes = None
    for a in reversed(st["answers"]):
        if a["gate"] == name and a["answer"] == "yes" and a["round"] == st["round"]:
            yes = a
            break
    after = [r for r in st["runs"] if r["round"] == st["round"] and r["status"] == "done"
             and (yes is None or r["n"] > yes["n"])]
    if yes is None and not after:
        return f"final gate {name}: no yes in round {st['round']}"
    final = after[-1]["done_stamp"] if after and (yes is None or after[-1]["n"] > yes["n"]) \
        else yes["stamp"]
    if env.stamp() != final:
        return "the current stamp differs from the final stamp (the worktree changed after the final gate)"
    return None


def owed_gates(st, cfg):
    """§8.4: active gates whose stage is done in this round, cursor past it, and no yes since."""
    flow = flow_def(cfg, st["flow"])
    out = []
    for name, g in active_gates(cfg, flow, st["level"]).items():
        if name in st["pending"]:
            continue
        run = _latest_run(st, g["after"], st["round"], ("done",))
        if run is None or st["cursor"] <= _idx(flow, g["after"]):
            continue
        if any(a["gate"] == name and a["answer"] == "yes" and a["n"] > run["n"]
               for a in st["answers"]):
            continue
        out.append(name)
    return sorted(out, key=lambda n: _idx(flow, active_gates(cfg, flow, st["level"])[n]["after"]))


# ---------------------------------------------------------------- apply

def apply(st, ev, configs, env):
    t, d = ev["type"], ev.get("data", {})
    if t not in E.CATALOGUE:
        raise Refused(f"unknown event type {t!r}")
    if ev.get("task") is not None and st["task"] is not None and ev["task"] != st["task"]:
        raise Refused("event task id differs from the record")
    _check_actor(st, ev)
    validate = env is not None

    def cfg_for(version):
        if validate and version == env.config_version:
            return env.config
        return configs(version)

    if t == "task.created":
        if st["exists"]:
            raise Refused(f"task {st['task']} exists already")
        if not TASK_ID.match(str(ev.get("task") or st["task"] or "")):
            raise Refused(f"bad task id {ev.get('task')!r}")
        if validate and d.get("config_version") != env.config_version:
            raise Refused("config_version is not the live config version")
        cfg = cfg_for(d["config_version"])
        flow = flow_def(cfg, d["flow"])
        names = level_names(cfg)
        level = d.get("level")
        if names is None and level:
            raise Refused("this project has no levels")
        if names is not None:
            if not level or level.get("chosen") not in names:
                raise Refused(f"level must be one of {names}")
        _check_repos(d.get("repos"))
        st.update(exists=True, state="ready", task=ev.get("task") or st["task"],
                  title=d.get("title"), goal=d.get("goal"), criteria=list(d.get("criteria", [])),
                  output=d.get("output"), links=list(d.get("links", [])), parent=d.get("parent"),
                  follows=d.get("follows"), flow=d["flow"], config_version=d["config_version"],
                  repos=copy.deepcopy(d["repos"]), cursor=0, round=1)
        if level:
            st.update(level=level["chosen"], level_chosen=level["chosen"],
                      level_proposed=level.get("proposed"),
                      level_reason=level.get("reason"))
        _finish(st, ev, flow)
        return

    if not st["exists"]:
        raise Refused(f"task {st['task']} does not exist")
    if st["state"] == "closed" and t not in CLOSED_OK:
        raise Refused(f"task closed: {st['resolution']}")
    cfg = cfg_for(st["config_version"])
    flow = flow_def(cfg, st["flow"])
    state = st["state"]

    def need(*states):
        if state not in states:
            raise Refused(f"{t}: not allowed in state {state!r}")

    def live_config():
        if validate and env.config_version != st["config_version"]:
            raise Refused(f"{t}: the project config changed since the task pinned "
                          f"{st['config_version'][:12]}; a human must migrate it")

    def match_running():
        run = st["running"]
        if run is None or d.get("stage") != run["stage"] or d.get("attempt") != run["attempt"]:
            raise Refused(f"{t}: stage {d.get('stage')!r} attempt {d.get('attempt')!r} "
                          "is not the running attempt")
        return run

    if t == "task.assigned":
        st.update(worker=d.get("worker"), session=d.get("session"))
    elif t == "task.updated":
        for k in ("title", "output", "links"):
            if k in d:
                st[k] = d[k]
    elif t == "task.repos_changed":
        need("ready", "gate", "shipped")
        _check_repos(d.get("repos"), st["repos"], env)
        st["repos"] = copy.deepcopy(d["repos"])
        st["yes_since_start"] = []
    elif t == "task.criteria_changed":
        st["criteria"] = list(d.get("criteria", []))
    elif t == "task.config_migrated":
        if d.get("from") != st["config_version"]:
            raise Refused("config_migrated: 'from' is not the pinned version")
        if validate and d.get("to") != env.config_version:
            raise Refused("config_migrated: 'to' is not the live config version")
        st["config_version"] = d["to"]
        flow = flow_def(cfg_for(d["to"]), st["flow"])
    elif t == "stage.started":
        need("ready")
        if st["pending"]:
            raise Refused("a gate is pending; no stage may start")
        if d.get("stage") != st["cursor_stage"]:
            raise Refused(f"stage {d.get('stage')!r} is not the cursor stage "
                          f"{st['cursor_stage']!r}")
        if d.get("attempt") != st["attempts"].get(d["stage"], 0) + 1:
            raise Refused(f"attempt must be {st['attempts'].get(d['stage'], 0) + 1}")
        if d.get("round") != st["round"]:
            raise Refused(f"round must be {st['round']}")
        if not st["worker"]:
            raise Refused("no worker is assigned")
        if d.get("worker") != st["worker"]:
            raise Refused(f"worker {d.get('worker')!r} is not the assigned worker")
        live_config()
        if validate:
            gates = gates_of(flow)
            for a in st["yes_since_start"]:
                if a["round"] == st["round"] and gates.get(a["gate"], {}).get("rebind", True) \
                        and a["stamp"] != d.get("stamp"):
                    raise StaleYes(a["gate"], d["stage"])
        st["attempts"][d["stage"]] = d["attempt"]
        st["running"] = {"stage": d["stage"], "attempt": d["attempt"], "round": st["round"],
                         "start_stamp": d.get("stamp")}
        st["runs"].append({"stage": d["stage"], "attempt": d["attempt"], "round": st["round"],
                           "status": "running", "start_stamp": d.get("stamp"),
                           "done_stamp": None, "outputs": {}, "n": st["n"] + 1})
        st["yes_since_start"] = []
        st["session"] = d.get("session", st["session"])
        st["state"] = "running"
    elif t == "contract.failed":
        pass
    elif t == "stage.done":
        need("running")
        run = match_running()
        live_config()
        if d.get("status") not in ("done", "split"):
            raise Refused("status must be done or split")
        if stage_def(flow, run["stage"]).get("read_only") and d.get("stamp") != run["start_stamp"]:
            raise Refused("read_only stage changed the worktree")
        rec = st["runs"][-1]
        rec.update(status=d["status"], done_stamp=d.get("stamp"),
                   outputs={o["path"]: o["sha256"] for o in d.get("outputs", [])},
                   n=st["n"] + 1)
        st["handoffs"].append({"stage": run["stage"], "attempt": run["attempt"],
                               "done": (d.get("handoff") or {}).get("done"),
                               "next": (d.get("handoff") or {}).get("next")})
        st["running"] = None
        st["state"] = "ready"
        if d["status"] == "done":
            st["cursor"] += 1
    elif t == "stage.blocked":
        need("running")
        match_running()
        for n in d.get("questions", []):
            if str(n) not in st["questions"]:
                raise Refused(f"question {n} was not asked")
        st["blocked_on"] = [str(n) for n in d.get("questions", [])]
        st["state"] = "blocked"
    elif t == "stage.unblocked":
        need("blocked")
        match_running()
        open_q = [n for n in st["blocked_on"] if not st["questions"][n]["answered"]]
        if open_q:
            raise Refused(f"questions not answered: {', '.join(open_q)}")
        st["blocked_on"] = []
        st["state"] = "running"
    elif t == "attempt.aborted":
        need("running", "blocked")
        match_running()
        st["runs"][-1]["status"] = "aborted"
        st["running"] = None
        st["blocked_on"] = []
        st["state"] = "ready"
    elif t == "gate.requested":
        need("ready", "gate", "shipped")
        gates = gates_of(flow)
        if d.get("gate") not in gates:
            raise Refused(f"gate {d.get('gate')!r} is not declared by flow {st['flow']}")
        if d["gate"] in st["pending"]:
            raise Refused(f"gate {d['gate']} is already pending")
        if state != "gate":
            st["leaving"] = []
        # A gate asked again needs a new answer: its earlier yes no longer counts (B2).
        st["yes_since_start"] = [a for a in st["yes_since_start"] if a["gate"] != d["gate"]]
        st["pending"][d["gate"]] = {
            "after_stage": d.get("after_stage", gates[d["gate"]]["after"]),
            "resume": _idx(flow, d.get("resume_cursor")),
            "resume_state": d.get("resume_state", "ready"), "stamp": d.get("stamp"),
            "requires": d.get("requires", [])}
        st["state"] = "gate"
    elif t == "gate.answered":
        need("gate")
        name = d.get("gate")
        if name not in st["pending"]:
            raise Refused(f"gate {name!r} is not pending")
        g = gates_of(flow)[name]
        p = st["pending"][name]
        ans = d.get("answer")
        if ans not in ("yes", "changes", "back"):
            raise Refused("answer must be yes, changes or back")
        rec = {"gate": name, "answer": ans, "stamp": d.get("stamp"), "round": st["round"],
               "n": st["n"] + 1}
        if ans == "yes":
            if validate:
                bad = [f"{i}: {s}" for i in g["requires"]
                       for s in [judge_require(st, cfg, flow, i, env)] if s != "pass"]
                if bad:
                    raise Refused("gate requires do not pass: " + "; ".join(bad))
            st["answers"].append(rec)
            if g.get("rebind", True):
                st["yes_since_start"].append(rec)
            del st["pending"][name]
            st["leaving"].append((p["resume"], p["resume_state"], True))
            if not st["pending"]:
                _leave_gate(st, flow)
        else:
            if set(st["pending"]) != {name}:
                raise Refused("other pending gates must be withdrawn first")
            after_i = _idx(flow, g["after"])
            target = after_i
            if ans == "back":
                if d.get("back_to") is None:
                    raise Refused("back needs back_to")
                target = _idx(flow, d["back_to"])
                if target > after_i:
                    raise Refused("back_to must be the gate's stage or an earlier one")
                ids = stage_ids(flow)[target:]
                for e in st["evidence"]:
                    if e["round"] == st["round"] and e["stage"] in ids:
                        e["superseded"] = True
            st["answers"].append(rec)
            st["pending"], st["leaving"] = {}, []
            st["cursor"] = target
            if p["resume_state"] == "shipped":
                st["round"] += 1
                st["yes_since_start"] = []
            st["state"] = "ready"
    elif t == "gate.withdrawn":
        need("gate")
        p = st["pending"].pop(d.get("gate"), None)
        if p is None:
            raise Refused(f"gate {d.get('gate')!r} is not pending")
        st["leaving"].append((p["resume"], p["resume_state"], False))
        if not st["pending"]:
            _leave_gate(st, flow)
    elif t in ("level.raised", "level.lowered"):
        need("ready", "running", "blocked", "gate", "shipped")
        names = level_names(cfg)
        if names is None:
            raise Refused("this project has no levels")
        if d.get("from") != st["level"]:
            raise Refused(f"level is {st['level']}, not {d.get('from')}")
        if d.get("to") not in names:
            raise Refused(f"level {d.get('to')!r} is not declared (top is {names[-1]})")
        up = names.index(d["to"]) > names.index(d["from"])
        if up != (t == "level.raised"):
            raise Refused(f"{t}: {d['from']} to {d['to']} goes the wrong way")
        st["level"] = d["to"]
        st["raises"].append({"type": t, "from": d["from"], "to": d["to"],
                             "reason": d.get("reason")})
    elif t == "evidence.added":
        need("running")
        match_running()
        st["evidence"].append({"stage": d["stage"], "attempt": d["attempt"],
                               "round": st["round"], "path": d.get("path"),
                               "sha256": d.get("sha256"), "kind": d.get("kind"),
                               "check": d.get("check"), "result": d.get("result"),
                               "stamp": d.get("stamp"), "superseded": False})
    elif t == "question.asked":
        if str(d.get("n")) in st["questions"]:
            raise Refused(f"question {d.get('n')} exists already")
        st["questions"][str(d["n"])] = {"text": d.get("text"), "answered": False,
                                        "answer": None, "relayed": False}
    elif t == "question.answered":
        q = st["questions"].get(str(d.get("n")))
        if q is None or q["answered"]:
            raise Refused(f"question {d.get('n')} is not open")
        q.update(answered=True, answer=d.get("answer"), relayed=bool(d.get("relayed")))
    elif t == "note.added":
        st["notes"].append({"kind": d.get("kind"), "text": d.get("text")})
    elif t == "correction.added":
        st["corrections"].append(d)
    elif t == "lesson.added":
        st["lessons"].append(d)
    elif t == "outbox.drafted":
        n = d.get("n")
        if not isinstance(n, int) or n != max([int(k) for k in st["outbox"]] or [0]) + 1:
            raise Refused("outbox numbers start at 1 and are never reused")
        st["outbox"][str(n)] = {"state": "drafted", "sha256": d.get("sha256"),
                                "target": d.get("target")}
    elif t == "outbox.approved":
        drafts = d.get("drafts") or []
        if not drafts:
            raise Refused("an approval with no numbers is refused")
        for item in drafts:
            o = st["outbox"].get(str(item.get("n")))
            if o is None or o["state"] != "drafted" or o["sha256"] != item.get("sha256"):
                raise Refused(f"draft {item.get('n')} cannot be approved")
            if validate and env.file_sha(f"outbox/{item['n']}.md") != o["sha256"]:
                raise Refused(f"draft {item['n']}: outbox/{item['n']}.md changed since it was "
                              "drafted (§8.9)")
        for item in drafts:
            st["outbox"][str(item["n"])]["state"] = "approved"
    elif t == "outbox.posted":
        o = st["outbox"].get(str(d.get("n")))
        if o is None or o["state"] != "approved" or o["sha256"] != d.get("sha256"):
            raise Refused(f"draft {d.get('n')} is not approved with this SHA-256")
        if validate and env.file_sha(f"outbox/{d['n']}.md") != o["sha256"]:
            raise Refused(f"draft {d['n']}: outbox/{d['n']}.md changed since it was approved (§8.9)")
        o["state"] = "posted"
    elif t == "outbox.withdrawn":
        o = st["outbox"].get(str(d.get("n")))
        if o is None or o["state"] not in ("drafted", "approved"):
            raise Refused(f"draft {d.get('n')} cannot be withdrawn")
        o["state"] = "withdrawn"
    elif t == "task.shipped":
        need("ready")
        if st["cursor"] < len(flow["stages"]):
            raise Refused("ship: the cursor is not at the end of the flow")
        if not flow.get("rounds"):
            raise Refused(f"ship: flow {st['flow']} declares no rounds")
        live_config()
        if validate:
            _ship_close_guard(st, cfg, env, d)
        st["shipped_stamp"] = d.get("stamp")
        st["links"] = st["links"] + list(d.get("links", []))
        st["state"] = "shipped"
    elif t == "round.started":
        need("shipped")
        if d.get("round") != st["round"] + 1:
            raise Refused(f"round must be {st['round'] + 1}")
        if d.get("repos") is not None:
            _check_repos(d["repos"], st["repos"], env)
            st["repos"] = copy.deepcopy(d["repos"])
        if d.get("entry_stage") is None:
            raise Refused("round.started needs entry_stage")
        entry = _idx(flow, d["entry_stage"])
        declared = (flow.get("rounds") or {}).get("entry")
        if declared is not None and entry > _idx(flow, declared):
            raise Refused(f"entry_stage {d['entry_stage']!r} is after rounds.entry {declared!r}")
        st["cursor"] = entry
        st["round"] += 1
        st["yes_since_start"] = []
        st["state"] = "ready"
    elif t == "cancel.requested":
        st["cancel_requested"] = d.get("reason")
    elif t == "task.cancelled":
        if st["running"] or st["pending"]:
            raise Refused("cancel: running attempt and pending gates go first in the batch")
        if any(o["state"] in ("drafted", "approved") for o in st["outbox"].values()):
            raise Refused("cancel: unposted drafts go first in the batch")
        st.update(state="closed", resolution="cancelled", closed_ts=ev.get("ts"))
    elif t == "task.retyped":
        need("ready", "gate")
        if st["pending"]:
            raise Refused("retype: pending gates of the old flow must be withdrawn first")
        st["flows_prev"].append(st["flow"])
        st["config_version"] = d["config_version"]
        new_cfg = cfg_for(d["config_version"])
        flow = flow_def(new_cfg, d["to_flow"])
        st["flow"] = d["to_flow"]
        st["cursor"] = _idx(flow, d.get("cursor"))
        if d.get("to_level"):
            st["level"] = d["to_level"]
    elif t == "task.closed":
        res = d.get("resolution")
        if res == "superseded":
            if not d.get("superseded_by"):
                raise Refused("superseded needs superseded_by")
            st["running"], st["pending"] = None, {}
            st.update(state="closed", resolution="superseded", closed_ts=ev.get("ts"))
        elif res == "done":
            need("ready", "shipped")
            if st["pending"]:
                raise Refused("close: a gate is pending")
            open_q = [n for n, q in st["questions"].items() if not q["answered"]]
            if open_q:
                raise Refused(f"close: open questions {', '.join(open_q)}")
            drafts = [n for n, o in st["outbox"].items() if o["state"] in ("drafted", "approved")]
            if drafts:
                raise Refused(f"close: drafts not posted or withdrawn: {', '.join(drafts)}")
            live_config()
            if state == "ready":
                if st["cursor"] < len(flow["stages"]):
                    raise Refused("close: the cursor is not at the end of the flow")
                if validate:
                    _ship_close_guard(st, cfg, env, d)
            else:
                if d.get("stamp") is None:
                    if ev["channel"] not in E.HUMAN_CHANNELS:
                        raise Refused("close with stamp null (worktree gone) is human-only")
                    if validate and any(os.path.exists(r["worktree"]) for r in st["repos"]):
                        raise Refused("close with stamp null: a worktree still exists")
                elif d.get("stamp") != st["shipped_stamp"] or \
                        (validate and env.stamp() != st["shipped_stamp"]):
                    raise Refused("close: the worktree changed since ship; start a round instead")
            st.update(state="closed", resolution="done", closed_ts=ev.get("ts"))
        else:
            raise Refused("resolution must be done or superseded")
    elif t == "task.reopened":
        need("closed")
        if st["resolution"] not in ("done", "cancelled"):
            raise Refused("a superseded task is not reopened")
        if d.get("round") != st["round"] + 1:
            raise Refused(f"round must be {st['round'] + 1}")
        _check_repos(d.get("repos"), st["repos"], env)
        entry = d.get("entry_stage") or (flow.get("rounds") or {}).get("entry") \
            or flow["stages"][0]["id"]
        st.update(state="ready", resolution=None, repos=copy.deepcopy(d["repos"]),
                  cursor=_idx(flow, entry), round=st["round"] + 1, yes_since_start=[],
                  pending={}, leaving=[], closed_ts=None)
    # approval.code_issued, approval.code_used, score.written, record.repaired: no state effect.
    if t in STAMPED and d.get("stamp"):
        st["last_stamp"] = d["stamp"]
    _finish(st, ev, flow)


def _ship_close_guard(st, cfg, env, d):
    if d.get("stamp") != env.stamp():
        raise Refused("the event stamp is not the current stamp")
    bad = ["required checks: " + "; ".join(b)] if (b := required_check_failures(st, cfg, env)) \
        else []
    fs = final_stamp_failure(st, cfg, env)
    if fs:
        bad.append(fs)
    if bad:
        raise Refused(" | ".join(bad))


def _finish(st, ev, flow):
    st["n"] += 1
    st["cursor_stage"] = _sid(flow, st["cursor"])
    if "seq" in ev:
        st["last"] = {"seq": ev["seq"], "hash": ev.get("hash"), "ts": ev.get("ts")}


# ---------------------------------------------------------------- plan a batch

def _cli(t, data):
    return {"type": t, "actor": dict(E.CLI_ACTOR), "channel": "agent", "data": data}


def gate_request(st, cfg, name, resume_state, env):
    flow = flow_def(cfg, st["flow"])
    g = gates_of(flow)[name]
    req = [{"item": i, "status": judge_require(st, cfg, flow, i, env)} for i in g["requires"]]
    return _cli("gate.requested", {
        "gate": name, "after_stage": g["after"], "resume_cursor": st["cursor_stage"],
        "resume_state": resume_state, "requested_by": dict(E.CLI_ACTOR),
        "stamp": env.stamp(), "requires": req})


def plan(st, primaries, configs, env):
    """Expand and validate the events of one command. Returns the full ordered batch."""
    work = copy.deepcopy(st)
    out = []

    def cfg():
        v = work["config_version"]
        return env.config if v == env.config_version else configs(v)

    def add(ev):
        apply(work, ev, configs, env)
        out.append(ev)

    for ev in primaries:
        t, d = ev["type"], ev.get("data", {})
        if t == "gate.answered" and d.get("answer") in ("changes", "back") and work["exists"]:
            for g in sorted(work["pending"]):
                if g != d.get("gate") and d.get("gate") in work["pending"]:
                    add(_cli("gate.withdrawn", {"gate": g, "reason": "answer_changes"}))
        if t == "task.cancelled" and work["exists"] and work["state"] != "closed":
            if work["running"]:
                r = work["running"]
                add(_cli("attempt.aborted", {"stage": r["stage"], "attempt": r["attempt"],
                                             "reason": "cancelled"}))
            for g in sorted(work["pending"]):
                add(_cli("gate.withdrawn", {"gate": g, "reason": "cancelled"}))
            for n in sorted(work["outbox"], key=int):
                if work["outbox"][n]["state"] in ("drafted", "approved"):
                    add(_cli("outbox.withdrawn", {"n": int(n), "reason": "cancelled"}))
        add(ev)
        if t == "stage.done" or (t == "level.raised" and work["state"] in ("ready", "gate",
                                                                           "shipped")):
            resume_state = "shipped" if work["state"] == "shipped" else "ready"
            if work["state"] == "gate":
                resume_state = "ready"
            for name in owed_gates(work, cfg()):
                add(gate_request(work, cfg(), name, resume_state, env))
    return out
