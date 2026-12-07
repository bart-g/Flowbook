"""Shared helpers for the T06 task-record tests (not a test module)."""

import copy
import hashlib
import json
import os
import subprocess
import tempfile

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}

# The example config of the T01 walk-throughs (evidence/T01/test-results.md, round 3).
EXAMPLE_CONFIG = {
    "version": 1,
    "records": {"path": ".flowbook/records", "staging": ".flowbook/staging"},
    "levels": {
        "L1": {"gates": ["ship"]},
        "L2": {"gates": ["plan", "ship"]},
        "L3": {"gates": ["plan", "impl", "ship"]},
        "default": "L2",
    },
    "flows": {
        "task": {
            "stages": [
                {"id": "understand", "skill": "skills/understand/SKILL.md"},
                {"id": "plan", "skill": "skills/plan/SKILL.md",
                 "outputs": [{"path": "PLAN.md", "required": True}]},
                {"id": "execute", "skill": "skills/execute/SKILL.md"},
                {"id": "review", "skill": "skills/review/SKILL.md",
                 "outputs": [{"path": "review-findings.md", "required": True}]},
                {"id": "test", "skill": "skills/test/SKILL.md", "checks": ["tests"]},
                {"id": "confirm", "skill": "skills/confirm/SKILL.md",
                 "outputs": [{"path": "change.md", "required": True}], "read_only": True},
            ],
            "gates": {"plan": {"after": "plan"}, "impl": {"after": "review"},
                      "ship": {"after": "confirm"}},
            "rounds": {"entry": "execute"},
        }
    },
}

MANAGER = {"kind": "manager", "id": "mgr"}
WORKER = {"kind": "worker", "id": "fb-w1"}
HUMAN = {"kind": "human", "id": "bart"}


def git(cwd, *args, check=True):
    env = dict(os.environ, **GIT_ENV)
    return subprocess.run(["git", "-C", str(cwd), *args], env=env, check=check,
                          capture_output=True, text=True)


def make_project(tmp, config=None):
    """A home repo (main checkout, used as the worktree) with one commit."""
    root = os.path.join(tmp, "home")
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    with open(os.path.join(root, ".gitignore"), "w") as f:
        f.write(".flowbook/records/\n.flowbook/staging/\n")
    with open(os.path.join(root, "app.py"), "w") as f:
        f.write("print('hi')\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    base = git(root, "rev-parse", "HEAD").stdout.strip()
    cfg = copy.deepcopy(config if config is not None else EXAMPLE_CONFIG)
    repos = [{"id": "home", "path": root, "worktree": root, "branch": "main",
              "target": "main", "base": base}]
    return root, cfg, repos


def ctx(root, cfg, actor, channel="agent"):
    from flowbook import ops
    return ops.Context(root=root, config=cfg, actor=actor, channel=channel)


def edit(root, text):
    """A code edit in the worktree: changes the stamp."""
    with open(os.path.join(root, "app.py"), "a") as f:
        f.write(text + "\n")


def staging_dir(root, cfg, task, stage, attempt):
    rel = cfg.get("records", {}).get("staging", ".flowbook/staging")
    return os.path.join(root, rel, task, f"{stage}-{attempt}")


def write_stage_files(root, cfg, task, stage, attempt, files=None, status="done",
                      done="did it", nxt="go on"):
    d = staging_dir(root, cfg, task, stage, attempt)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "handoff.md"), "w") as f:
        f.write(f"## Status\n{status}\n\n## Done\n{done}\n\n## Next\n{nxt}\n")
    for name, text in (files or {}).items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    return d


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record_check(c, task, stage, attempt, check, result, name=None):
    """One check result: the log goes to staging, the CLI hashes, copies and stamps it.
    The `record evidence` verb on top of this is T08."""
    from flowbook import ops
    d = staging_dir(c.root, c.config, task, stage, attempt)
    os.makedirs(d, exist_ok=True)
    name = name or f"{check}.log"
    with open(os.path.join(d, name), "w") as f:
        f.write(f"{check}: {result}\n")
    return ops.record_evidence(c, task, name, kind="check", check=check, result=result)


def run_stage(root, cfg, task, worker_ctx, files=None, status="done", checks=None):
    """Start the stage at the cursor, record checks, write stage files, end it."""
    from flowbook import ops
    started = ops.stage_start(worker_ctx, task)
    stage, attempt = started["data"]["stage"], started["data"]["attempt"]
    for name, result in (checks or {}).items():
        record_check(worker_ctx, task, stage, attempt, name, result)
    write_stage_files(root, cfg, task, stage, attempt, files, status)
    return ops.stage_done(worker_ctx, task)


def read_events(root, task, cfg=None):
    rel = (cfg or EXAMPLE_CONFIG)["records"]["path"]
    p = os.path.join(root, rel, "tasks", task, "events.jsonl")
    with open(p, "rb") as f:
        return [json.loads(line) for line in f.read().splitlines()]


def new_task(c, task, repos, level="L2", worker="fb-w1", **kw):
    from flowbook import ops
    args = dict(title="Example", flow="task", goal="Do the thing", criteria=["it works"],
                output="code", repos=repos, links=[], worker=worker, session="continue")
    if level is not None:
        args["level"] = {"proposed": level, "chosen": level, "reason": "test"}
    args.update(kw)
    return ops.task_new(c, task, **args)


class TempProject:
    """Context manager: a temp folder with a project in it."""

    def __init__(self, config=None):
        self.config = config

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root, self.cfg, self.repos = make_project(self._tmp.name, self.config)
        return self

    def __exit__(self, *exc):
        self._tmp.cleanup()
