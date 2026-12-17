"""Operations that change a task record. Each runs the full write protocol (§2.3)."""

import hashlib
import os
import re
import shutil
import subprocess
import sys

from . import board
from . import events as E
from . import machine as M
from . import records as R
from . import stamp as S
from . import taskmd

Refused = M.Refused


class ContractFailed(Exception):
    """§5.4: the stage contract is not met. `contract.failed` was recorded; state unchanged."""

    def __init__(self, stage, attempt, missing):
        super().__init__(f"stage {stage} attempt {attempt}: contract not met: "
                         + ", ".join(missing))
        self.stage, self.attempt, self.missing = stage, attempt, missing


def config_version(cfg):
    """§6.5: SHA-256 of the canonical form of the resolved config."""
    return hashlib.sha256(E.canonical(cfg)).hexdigest()


class Context:
    """Who is writing, through which channel, against which project config."""

    def __init__(self, root, config, actor, channel="agent", clock=None, stamp_fn=None):
        self.root, self.config, self.actor, self.channel = root, config, dict(actor), channel
        self.clock = clock or E.now_ts
        self.stamp_fn = stamp_fn or S.compute
        self.settings = R.settings(config, root)
        self.records = R.Records(self.settings)
        self.version = config_version(config)


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _base_ok(repo):
    """§4.4: a new base must be a commit on the target (remote-tracking ref if there is one)."""
    def git(*a):
        return subprocess.run(["git", "-C", repo["path"], *a], capture_output=True, text=True,
                              env=R.git_env())
    ref = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{repo['target']}@{{upstream}}")
    ref = ref.stdout.strip() if ref.returncode == 0 and ref.stdout.strip() else repo["target"]
    return git("merge-base", "--is-ancestor", repo["base"], ref).returncode == 0


def _env(ctx, task, st, repos=None):
    tdir = ctx.records.task_dir(task)

    def file_sha(rel):
        p = os.path.join(tdir, rel)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            return None
        return _sha_file(p)

    def stamp_now():
        try:
            return ctx.stamp_fn(repos or st["repos"])
        except S.StampError as e:
            raise Refused(f"cannot compute the worktree stamp: {e}") from None

    return M.Env(ctx.config, ctx.version, stamp_now, file_sha, _base_ok)


def _snapshots(ctx):
    return ctx.records.load_snapshot


def load(ctx, task):
    """The folded state, read only (no lock, a torn tail ignored)."""
    _check_id(task, ctx.records)
    evs = ctx.records.read(task)
    st = M.fold(evs, _snapshots(ctx)) if evs else M.initial(task)
    st["task"] = task
    return st


def _check_id(task, rec=None):
    """A well-formed id that matches the task folder's name exactly. The folder names are listed
    because a file system may ignore case: `t1` would then open the files of T1."""
    if not isinstance(task, str) or not M.TASK_ID.match(task):
        raise Refused(f"bad task id {task!r}")
    d = os.path.join(rec.path, "tasks") if rec is not None else None
    names = os.listdir(d) if d and os.path.isdir(d) else []
    if task not in names:
        near = sorted(n for n in names if n.lower() == task.lower())
        if near:
            raise Refused(f"there is no task {task}; did you mean {near[0]}? Task ids must match "
                          "in case; nothing written")


def _seal_batch(task, prior, batch, ts):
    seq = len(prior) + 1
    prev = prior[-1]["hash"] if prior else E.ZERO_HASH
    out = []
    for i, ev in enumerate(batch):
        body = {"v": E.VERSION, "seq": seq + i, "ts": ts, "task": task, "type": ev["type"],
                "actor": ev["actor"], "channel": ev["channel"], "data": ev.get("data", {})}
        if len(batch) > 1:
            body["batch"] = {"first": seq, "n": len(batch)}
        sealed = E.seal(body, prev)
        prev = sealed["hash"]
        out.append(sealed)
    return out


def _scan_batch(ctx, batch, files=()):
    items = [(f"{ev['type']} data", E.canonical(ev.get("data", {})).decode("utf-8"))
             for ev in batch]
    for label, data in files:
        items.append((label, data.decode("utf-8", errors="replace")))
    R.scan(ctx.config, items)


def _write(ctx, task, prior, batch, st_before):
    """§2.3 steps 6 to 8 for an already planned and scanned batch."""
    rec = ctx.records
    sealed = _seal_batch(task, prior, batch, ctx.clock())
    rec.append(task, sealed)
    all_evs = prior + sealed
    st = M.fold(all_evs, rec.load_snapshot)
    rec.write_atomic(os.path.join(rec.task_dir(task), "task.md"),
                     taskmd.render(st, rec.load_snapshot(st["config_version"])).encode("utf-8"),
                     point="rendered")
    board.write(rec)
    types = ", ".join(e["type"] for e in sealed)
    try:
        rec.commit(f"{task}: {types}", paths=[f"tasks/{task}/events.jsonl"])
    except R.NotCommitted as e:
        raise R.NotCommitted(f"{task}: {types} IS recorded in events.jsonl but NOT committed to the "
                             f"records history ({e}). Do not run the command again: the event "
                             "would be written twice. Run `flowbook check`.") from None
    return sealed


def _render_task(rec, task, evs):
    """Write one task's task.md from its events, if it is not already so. True if it wrote."""
    st = M.fold(evs, rec.load_snapshot)
    text = taskmd.render(st, rec.load_snapshot(st["config_version"])).encode("utf-8")
    path = os.path.join(rec.task_dir(task), "task.md")
    if os.path.isfile(path):
        with open(path, "rb") as f:
            if f.read() == text:
                return False
    rec.write_atomic(path, text)
    return True


def settle(ctx, own=None, own_repaired=None):
    """§2.3 step 2 for every task but `own`, under the lock and before anything is committed:
    finish what a killed writer left, so that a commit never holds half a batch. A task with any
    other fault (also a deleted or shortened log) is left as it is and its folder stays out of the
    commit, with a warning; it does not stop the command, because the command does not write that
    task. A missing task.md is rendered again.
    `own` is the task being written, already repaired by the caller; `own_repaired` holds its
    events if that repair dropped something. All repairs go into one commit that names them."""
    rec = ctx.records
    rec.held = []
    done, logs = [], []
    if own_repaired:
        logs.append(f"tasks/{own}/events.jsonl")
        _render_task(rec, own, own_repaired)
        done.append(f"{own}: record.repaired")
    for task in rec.unsettled():
        if task == own:
            continue
        try:
            evs, dropped = rec.repair(task, ctx.clock())
        except R.RecordError as e:
            rec.held.append(f"tasks/{task}")
            print(f"flowbook: warning: task {task} is damaged and was left out of the commit: "
                  f"{str(e).removeprefix(f'task {task}: ')}; run `flowbook check` for the detail",
                  file=sys.stderr)
            continue
        if dropped:
            done.append(f"{task}: " + ("record.repaired" if evs else
                                       "unfinished first write dropped"))
            logs.append(f"tasks/{task}/events.jsonl")
            R.fault("repaired")
        try:
            if evs and _render_task(rec, task, evs):
                done.append(f"render: {task} task.md")
        except (R.RecordError, M.Refused, ValueError):
            pass    # the log is whole but does not fold: `wf check` C3 reports it
    if done:
        board.write(rec)
        rec.commit("; ".join(done), paths=[p for p in logs if os.path.exists(
            os.path.join(rec.path, p))])


SNAPSHOT_TYPES = ("task.created", "task.config_migrated", "task.retyped")


def _transact(ctx, task, build, files_fn=None, creating=False):
    """Run one command under the lock. `build(st, env)` returns the primary events.
    Notify messages (one-time codes, T07) are sent after the lock is released."""
    from . import channel
    sent = []                  # filled only once the batch that records the codes is written
    try:
        return _transact_locked(ctx, task, build, files_fn, creating, sent)
    finally:
        channel.deliver(ctx, sent)


def _finish_batch(ctx, task, st, prior, primaries, batch, env, msgs):
    """T07 under the lock: the human-channel guard (§2.3, §7.3) and the codes `gate.requested`
    asks for when a notify adapter exists (§7.3 point 1)."""
    from . import channel
    extra = []

    def replan(more):
        extra.extend(more)
        return M.plan(st, list(primaries) + extra, ctx.records.load_snapshot, env)
    guard = getattr(ctx, "guard", None)
    if guard is not None:
        batch = guard(ctx, task, prior, batch, env, replan)
    codes, new_msgs = channel.gate_codes(ctx, st, batch)
    if codes:
        batch = replan(codes)
        msgs.extend(new_msgs)
    return batch


def _transact_locked(ctx, task, build, files_fn, creating, msgs):
    _check_id(task, ctx.records)
    rec = ctx.records
    with rec.lock():
        R.fault("locked")
        rec.ensure_repo()
        prior, repaired = rec.load_and_repair(task, ctx.clock())
        settle(ctx, task, prior if repaired else None)      # commits the repairs on their own
        st = M.fold(prior, rec.load_snapshot) if prior else M.initial(task)
        st["task"] = task
        env = _env(ctx, task, st)
        try:
            primaries = build(st, env)
            if creating:
                env = _env(ctx, task, st, primaries[0]["data"]["repos"])
            batch = M.plan(st, primaries, rec.load_snapshot, env)
            notes = []
            batch = _finish_batch(ctx, task, st, prior, primaries, batch, env, notes)
        except M.StaleYes as stale:
            req = M.gate_request(st, ctx.config, stale.gate, "ready", env)
            batch = M.plan(st, [req], rec.load_snapshot, env)
            pending = []
            batch = _finish_batch(ctx, task, st, prior, [req], batch, env, pending)
            _write(ctx, task, prior, batch, st)
            msgs.extend(pending)
            raise
        except ContractFailed as cf:
            fail = [{"type": "contract.failed", "actor": dict(E.CLI_ACTOR), "channel": "agent",
                     "data": {"stage": cf.stage, "attempt": cf.attempt, "missing": cf.missing}}]
            _write(ctx, task, prior, M.plan(st, fail, rec.load_snapshot, env), st)
            raise
        files = files_fn(st, batch) if files_fn else []
        _scan_batch(ctx, batch, [(lbl, data) for lbl, data, _ in files])
        if creating or any(e["type"] in SNAPSHOT_TYPES for e in batch):
            rec.write_snapshot(ctx.version, ctx.config)
        for _, data, dest in files:       # staging copy-in: the same bytes that were hashed
            rec.write_atomic(dest, data)  # and scanned (S3), after the scan, before the append
            R.fault("copying")
        written = _write(ctx, task, prior, batch, st)
        msgs.extend(notes)
        return written


def _ev(ctx, t, data):
    return {"type": t, "actor": dict(ctx.actor), "channel": ctx.channel, "data": data}


# ------------------------------------------------------------------ operations

def task_new(ctx, task, title, flow, goal, criteria, output, repos, level=None, links=(),
             worker=None, session="continue", parent=None, follows=None):
    data = {"title": title, "flow": flow, "goal": goal, "criteria": list(criteria),
            "output": output, "repos": repos, "config_version": ctx.version,
            "links": list(links)}
    if level is not None:
        data["level"] = level
    if parent:
        data["parent"] = parent
    if follows:
        data["follows"] = follows

    def build(st, env):
        out = [_ev(ctx, "task.created", data)]
        if worker:
            out.append(_ev(ctx, "task.assigned", {"worker": worker, "session": session}))
        return out
    return _transact(ctx, task, build, creating=True)


def _session(cfg, flow, sdef):
    return sdef.get("session") or flow.get("session") or cfg.get("session") or "continue"


def stage_start(ctx, task):
    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {task} does not exist")
        sid = st["cursor_stage"]
        if sid is None:
            raise Refused("the cursor is at the end of the flow")
        flow = M.flow_def(ctx.config, st["flow"]) if st["config_version"] == ctx.version else \
            M.flow_def(ctx.records.load_snapshot(st["config_version"]), st["flow"])
        return [_ev(ctx, "stage.started", {
            "stage": sid, "attempt": st["attempts"].get(sid, 0) + 1, "round": st["round"],
            "session": _session(ctx.config, flow, M.stage_def(flow, sid)),
            "worker": ctx.actor["id"] if ctx.actor["kind"] == "worker" else st["worker"],
            "stamp": env.stamp()})]
    ev = _transact(ctx, task, build)[-1]
    os.makedirs(staging_dir(ctx, task, ev["data"]["stage"], ev["data"]["attempt"]),
                exist_ok=True)
    return ev


def staging_dir(ctx, task, stage, attempt):
    home = _home_worktree(ctx, task)   # the staging folder is in the home worktree (§2.2)
    return os.path.join(home, ctx.settings.staging, task, f"{stage}-{attempt}")


def _home_worktree(ctx, task):
    evs = ctx.records.read(task)
    st = M.fold(evs, ctx.records.load_snapshot)
    return st["repos"][0]["worktree"]


def parse_handoff(text):
    fields, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^## (.+?)\s*$", line)
        if m:
            cur = m.group(1)
            fields[cur] = []
        elif cur is not None:
            fields[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in fields.items()}


RESERVED = {"events.jsonl", "task.md", "evidence", "outbox"}


def _staging_attempt(st, ctx, task, run):
    base = os.path.join(st["repos"][0]["worktree"], ctx.settings.staging)
    d = os.path.join(base, task, f"{run['stage']}-{run['attempt']}")
    if os.path.lexists(d) and os.path.realpath(d) != os.path.join(os.path.realpath(base), task,
                                                                   f"{run['stage']}-{run['attempt']}"):
        raise Refused("the staging folder is a link; refused")
    return d


def _recorded(st, run):
    """Evidence paths already recorded in the running attempt, with their SHA-256."""
    return {e["path"]: e["sha256"] for e in st["evidence"]
            if e["stage"] == run["stage"] and e["attempt"] == run["attempt"]}


def _list_files(d):
    out = []
    for dirpath, dirnames, files in os.walk(d):
        for name in dirnames:             # a linked subfolder is refused, not skipped (N2)
            if os.path.islink(os.path.join(dirpath, name)):
                raise Refused("staging folder is a link: "
                              f"{os.path.relpath(os.path.join(dirpath, name), d)}")
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            if os.path.islink(p):
                raise Refused(f"staging file is a link: {os.path.relpath(p, d)}")
            out.append(os.path.relpath(p, d))
    return sorted(out)


def stage_done(ctx, task):
    copies = {}

    def build(st, env):
        run = st["running"]
        if not st["exists"] or run is None or st["state"] != "running":
            raise Refused("stage done: no stage attempt is running")
        cfg = ctx.config if st["config_version"] == ctx.version else \
            ctx.records.load_snapshot(st["config_version"])
        flow = M.flow_def(cfg, st["flow"])
        sdef = M.stage_def(flow, run["stage"])
        d = _staging_attempt(st, ctx, task, run)
        files = _list_files(d) if os.path.isdir(d) else []
        missing = []
        hand = {}
        if "handoff.md" in files:
            with open(os.path.join(d, "handoff.md"), encoding="utf-8", errors="replace") as f:
                hand = parse_handoff(f.read())
        else:
            missing.append("handoff.md")
        status = (hand.get("Status") or "").split("\n")[0].strip()
        if "handoff.md" in files:
            for field in ["Status", "Done", "Next"] + [x for x in sdef.get("handoff", [])
                                                      if x not in ("Status", "Done", "Next")]:
                if not hand.get(field):
                    missing.append(f"handoff:{field}")
            if hand.get("Status") and status not in ("done", "split"):
                missing.append("handoff:Status (done or split)")
        for o in sdef.get("outputs", []):
            p = os.path.join(d, o["path"])
            if o.get("required") and (not os.path.isfile(p) or os.path.getsize(p) == 0):
                missing.append(o["path"])
        have = {e["check"] for e in st["evidence"] if e.get("check")
                and e["stage"] == run["stage"] and e["attempt"] == run["attempt"]
                and e.get("result") in ("pass", "fail")}
        missing += [f"check:{c}" for c in M.checks_of(sdef) if c not in have]
        if missing:
            raise ContractFailed(run["stage"], run["attempt"], missing)

        at_task = {o["path"] for o in sdef.get("outputs", []) if o.get("at") == "task"}
        declared = {o["path"] for o in sdef.get("outputs", [])}
        evdir = f"evidence/{run['stage']}-{run['attempt']}"
        prim, outputs = [], []
        recorded = _recorded(st, run)
        for rel in files:
            src = os.path.join(d, rel)
            dest_rel = rel if rel in at_task else f"{evdir}/{rel}"
            if rel in at_task and (rel.split("/")[0] in RESERVED or rel.startswith(".")):
                raise Refused(f"output {rel!r} would overwrite the record; refused")
            with open(src, "rb") as f:
                data = f.read()           # read once: hash, scan and copy these bytes (S3)
            sha = hashlib.sha256(data).hexdigest()
            if dest_rel in recorded:      # recorded earlier in this attempt: written once (N1)
                if recorded[dest_rel] != sha:
                    raise Refused(f"{rel} changed since it was recorded as evidence; restore it "
                                  "or record the new result under a new name")
                if rel in declared:
                    outputs.append({"path": rel, "sha256": sha})
                continue
            copies[rel] = (data, os.path.join(ctx.records.task_dir(task), dest_rel))
            prim.append({"type": "evidence.added", "actor": dict(E.CLI_ACTOR),
                         "channel": "agent", "data": {
                             "stage": run["stage"], "attempt": run["attempt"], "path": dest_rel,
                             "sha256": sha, "bytes": len(data), "kind": "output",
                             "stamp": env.stamp()}})
            if rel in declared:
                outputs.append({"path": rel, "sha256": sha})
        prim.append(_ev(ctx, "stage.done", {
            "stage": run["stage"], "attempt": run["attempt"], "status": status,
            "handoff": {"done": hand.get("Done"), "next": hand.get("Next")},
            "outputs": outputs, "stamp": env.stamp()}))
        # Path triggers (§6.3, §8.4): evaluated first, so a raise can make the gate of the stage
        # that just ended active (T07).
        from . import levels
        raised = levels.path_raise(cfg, st, env.stamp())
        return ([raised] if raised else []) + prim

    def files_fn(st, batch):
        return [(f"staging file {rel}", data, dest) for rel, (data, dest) in copies.items()]
    return _transact(ctx, task, build, files_fn)


def _running_ev(ctx, t, extra):
    def build(st, env):
        run = st["running"] or {}
        return [_ev(ctx, t, dict({"stage": run.get("stage"), "attempt": run.get("attempt")},
                                 **extra))]
    return build


def stage_block(ctx, task, reason, questions=()):
    return _transact(ctx, task, _running_ev(ctx, "stage.blocked",
                                            {"reason": reason, "questions": list(questions)}))


def stage_unblock(ctx, task, answer_refs=()):
    return _transact(ctx, task, _running_ev(ctx, "stage.unblocked",
                                            {"answer_refs": list(answer_refs)}))


def attempt_abort(ctx, task, reason):
    return _transact(ctx, task, _running_ev(ctx, "attempt.aborted", {"reason": reason}))


def task_ship(ctx, task, links=()):
    return _transact(ctx, task, lambda st, env: [_ev(ctx, "task.shipped", {
        "stamp": env.stamp(), "links": list(links)})])


def round_start(ctx, task, reason, source, entry=None, repos=None):
    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {task} does not exist")
        flow = M.flow_def(ctx.records.load_snapshot(st["config_version"]), st["flow"])
        e = entry or (flow.get("rounds") or {}).get("entry")
        if not e:
            raise Refused(f"flow {st['flow']} declares no rounds.entry")
        data = {"round": st["round"] + 1, "entry_stage": e, "reason": reason, "source": source}
        if repos is not None:
            data["repos"] = repos
        return [_ev(ctx, "round.started", data)]
    return _transact(ctx, task, build)


def task_close(ctx, task, reason, resolution="done", worktree_gone=False, superseded_by=None):
    def build(st, env):
        data = {"resolution": resolution, "reason": reason,
                "stamp": None if worktree_gone or resolution == "superseded" else env.stamp()}
        if superseded_by:
            data["superseded_by"] = superseded_by
        return [_ev(ctx, "task.closed", data)]
    return _transact(ctx, task, build)


def cancel_request(ctx, task, reason):
    return _transact(ctx, task, lambda st, env: [_ev(ctx, "cancel.requested",
                                                     {"reason": reason})])


CLI_STAMPED = ("gate.answered", "stage.started", "task.shipped", "gate.requested")


def record_evidence(ctx, task, name, kind, check=None, result=None):
    """`evidence.added` for one file in the running attempt's staging folder (§4.3). The CLI
    reads the file once, computes `sha256`, `bytes` and `stamp`, and copies it to
    `evidence/<stage>-<attempt>/<name>`. The `record evidence` verb on top of this is T08."""
    if kind not in ("output", "check", "log", "external"):
        raise Refused(f"unknown evidence kind {kind!r}")
    if (check is None) != (result is None) or result not in (None, "pass", "fail", "info"):
        raise Refused("a check needs a result (pass, fail or info), and a result needs a check")
    if (kind == "check") != (check is not None):
        raise Refused("kind check needs a check name, and a check name needs kind check")
    if kind == "external":     # §4.3: outside git; the records folder has no ignored place yet
        raise Refused("kind external is not supported yet: it must stay outside the records "
                      "git history (spec §4.3)")
    if os.path.isabs(name) or ".." in name.split("/") or name.startswith("."):
        raise Refused(f"evidence path {name!r} must be relative to the staging folder")
    held = {}

    def build(st, env):
        run = st["running"]
        if not st["exists"] or run is None:
            raise Refused("evidence is accepted only while a stage attempt is running")
        base = _staging_attempt(st, ctx, task, run)
        src = os.path.join(base, name)
        if os.path.realpath(src) != os.path.join(os.path.realpath(base), os.path.normpath(name)):
            raise Refused(f"evidence path {name!r} goes through a link; refused")   # N2
        if os.path.islink(src) or not os.path.isfile(src):
            raise Refused(f"no regular file {name!r} in the staging folder")
        rel = f"evidence/{run['stage']}-{run['attempt']}/{name}"
        if rel in _recorded(st, run):     # an evidence file is written once (N1)
            raise Refused(f"{name!r} is already recorded in this attempt; use a new name")
        with open(src, "rb") as f:
            data = f.read()
        held["file"] = (f"evidence {name}", data, os.path.join(ctx.records.task_dir(task), rel))
        d = {"stage": run["stage"], "attempt": run["attempt"], "path": rel,
             "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "kind": kind,
             "stamp": env.stamp()}
        if check is not None:
            d.update(check=check, result=result)
        return [_ev(ctx, "evidence.added", d)]
    return _transact(ctx, task, build, lambda st, batch: [held["file"]])


def append(ctx, task, type_, data):
    """Any catalogue event, through the full protocol and every guard. The verbs of T07 to T09
    build on this. For events whose stamp the CLI computes, a given stamp is replaced."""
    if type_ not in E.CATALOGUE:
        raise Refused(f"unknown event type {type_!r}")
    if type_ == "outbox.drafted":
        raise Refused("outbox.drafted: use outbox.add, which hashes the draft itself")
    if type_ == "evidence.added":
        raise Refused("evidence.added: use record_evidence, which hashes the file itself")
    if type_ == "stage.done":
        raise Refused("stage.done: use stage_done, which checks the contract and hashes the "
                      "outputs itself")

    def build(st, env):
        d = dict(data)
        if st["exists"] and (type_ in CLI_STAMPED
                             or (type_ == "task.closed" and d.get("resolution") == "done"
                                 and d.get("stamp") is not None)):
            d["stamp"] = env.stamp()
        return [_ev(ctx, type_, d)]
    return _transact(ctx, task, build)
