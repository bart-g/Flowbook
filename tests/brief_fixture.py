"""Shared fixture for the T11 brief tests (not a test module).

A task record built from hand-written events with fixed paths, so the brief is the same bytes on
every machine. No git, no clock: the brief renderer reads only events and the config snapshot.
"""

import copy

from flowbook import machine as M
from flowbook import ops

TASK = "T7"
WORKTREE = "/work/home"
BASE = "a" * 40
STAMP = {"home": "b" * 64}

CONFIG = {
    "version": 1,
    "records": {"path": ".flowbook/records", "staging": ".flowbook/staging"},
    "levels": {
        "L1": {"gates": ["ship"]},
        "L2": {"gates": ["plan", "ship"]},
        "L3": {"gates": ["plan", "impl", "ship"]},
        "default": "L2",
    },
    "authority": {"commit": "human", "push": "agent", "open_change_request": "human",
                  "post": "outbox", "paid_build": "approval"},
    "budgets": {"context_pct": 70},
    "flows": {
        "feature": {
            "stages": [
                {"id": "understand", "skill": "skills/understand/SKILL.md", "read_only": True,
                 "outputs": [{"path": "context.md", "required": True}]},
                {"id": "plan", "skill": "skills/plan/SKILL.md", "read_only": True,
                 "outputs": [{"path": "PLAN.md", "required": True},
                             {"path": "plan.md", "at": "task", "required": False}],
                 "handoff": ["Status", "Done", "Next", "Acceptance criteria"],
                 "checks": ["lint"], "session": "fresh",
                 "budget": {"context_pct": 50, "steps": 12}},
                {"id": "execute", "skill": "skills/execute/SKILL.md"},
                {"id": "test", "skill": "skills/test/SKILL.md", "checks": ["tests"]},
                {"id": "confirm", "skill": "skills/confirm/SKILL.md", "read_only": True},
            ],
            "gates": {"plan": {"after": "plan"}, "impl": {"after": "execute"},
                      "ship": {"after": "confirm", "label": "Ship it"}},
            "rounds": {"entry": "execute"},
        }
    },
}

MANAGER = {"kind": "manager", "id": "mgr"}
WORKER = {"kind": "worker", "id": "fb-w1"}
HUMAN = {"kind": "human", "id": "owner"}


def _ev(type_, actor, data, channel="agent"):
    return {"type": type_, "actor": dict(actor), "channel": channel, "data": data}


def events(cfg=None, level="L2"):
    """The events of task T7: understand done, plan attempt 1 split, plan attempt 2 running."""
    cfg = cfg or CONFIG
    created = {"title": "Add a CSV export", "flow": "feature",
               "goal": "Users can export the stock list as CSV.",
               "criteria": ["The export has one row per item.", "The header names every column."],
               "output": "Code and tests in the home repo.",
               "repos": [{"id": "home", "path": WORKTREE, "worktree": WORKTREE,
                          "branch": "t7-export", "target": "main", "base": BASE}],
               "config_version": ops.config_version(cfg), "links": []}
    if level:
        created["level"] = {"proposed": level, "chosen": level, "reason": "touches output"}
    plan = [
        _ev("task.created", MANAGER, created),
        _ev("task.assigned", MANAGER, {"worker": "fb-w1", "session": "continue"}),
        _ev("stage.started", WORKER, {"stage": "understand", "attempt": 1, "round": 1,
                                      "session": "continue", "worker": "fb-w1", "stamp": STAMP}),
        _ev("stage.done", WORKER, {"stage": "understand", "attempt": 1, "status": "done",
                                   "handoff": {"done": "Read the ticket and the report code.",
                                               "next": "Plan the export."},
                                   "outputs": [], "stamp": STAMP}),
        _ev("question.asked", WORKER, {"n": 1, "text": "Keep the old column order?",
                                       "options": ["yes", "no"], "recommendation": "yes"}),
        _ev("question.answered", HUMAN, {"n": 1, "answer": "Yes, keep it.", "relayed": False},
            channel="tty"),
        _ev("question.asked", WORKER, {"n": 2, "text": "Still open, never answered?",
                                       "options": [], "recommendation": ""}),
        _ev("correction.added", MANAGER, {"date": "2026-12-01", "did": "Wrote to the records",
                                          "wanted": "Write only to the staging folder"}),
        _ev("stage.started", WORKER, {"stage": "plan", "attempt": 1, "round": 1,
                                      "session": "fresh", "worker": "fb-w1", "stamp": STAMP}),
        _ev("stage.done", WORKER, {"stage": "plan", "attempt": 1, "status": "split",
                                   "handoff": {"done": "Wrote half of the plan.",
                                               "next": "Finish the test part of the plan."},
                                   "outputs": [], "stamp": STAMP}),
        _ev("stage.started", WORKER, {"stage": "plan", "attempt": 2, "round": 1,
                                      "session": "fresh", "worker": "fb-w1", "stamp": STAMP}),
    ]
    out = []
    for ev in plan:
        out += ops._seal_batch(TASK, out, [ev], "2026-12-08T10:00:00Z")
    return out


def state(cfg=None, level="L2"):
    cfg = copy.deepcopy(cfg or CONFIG)
    st = M.fold(events(cfg, level), lambda version: cfg)
    st["task"] = TASK
    return st, cfg
