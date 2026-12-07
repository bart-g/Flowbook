"""AC1a illegal transitions refused; AC1c a dead attempt can be aborted; §8.2 guards."""

import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402
from flowbook.machine import Refused  # noqa: E402


class Base(unittest.TestCase):
    config = None

    def setUp(self):
        self.p = h.TempProject(self.config)
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def new(self, task="T1", **kw):
        return h.new_task(self.m, task, kw.pop("repos", self.repos), **kw)

    def count(self, task="T1"):
        return len(h.read_events(self.root, task, self.cfg))

    def refused(self, fn, *a, **kw):
        before = self.count()
        with self.assertRaises(Refused) as cm:
            fn(*a, **kw)
        self.assertEqual(self.count(), before, "a refused event must leave no trace")
        return cm.exception

    def to_plan_gate(self):
        self.new()
        h.run_stage(self.root, self.cfg, "T1", self.w)                       # understand
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "plan"})  # plan -> gate
        self.assertEqual(ops.load(self.m, "T1")["state"], "gate")


class Create(Base):
    def test_created_state(self):
        self.new()
        st = ops.load(self.m, "T1")
        self.assertEqual((st["state"], st["cursor_stage"], st["round"]), ("ready", "understand", 1))
        self.assertEqual(st["worker"], "fb-w1")
        evs = h.read_events(self.root, "T1")
        self.assertEqual([e["type"] for e in evs], ["task.created", "task.assigned"])
        self.assertEqual(evs[0]["batch"], {"first": 1, "n": 2})

    def test_id_used(self):
        self.new()
        self.refused(self.new)

    def test_bad_inputs(self):
        for kw in ({"flow": "nope"}, {"level": "L9"}, {"level": None}):
            with self.assertRaises(Refused):
                self.new("T2", **kw)
        with self.assertRaises(Refused):
            self.new("bad id!")
        bad_repo = [dict(self.repos[0], id="Home")]
        with self.assertRaises(Refused):
            self.new("T3", repos=bad_repo)

    def test_worker_cannot_create(self):
        with self.assertRaises(Refused):
            h.new_task(self.w, "T1", self.repos)

    def test_snapshot_written(self):
        self.new()
        st = ops.load(self.m, "T1")
        snap = os.path.join(self.root, ".flowbook/records/config", st["config_version"] + ".json")
        with open(snap) as f:
            self.assertEqual(json.load(f), self.cfg)


class Illegal(Base):
    def test_start_while_gate_pending(self):
        self.to_plan_gate()
        e = self.refused(ops.stage_start, self.w, "T1")
        self.assertIn("gate", str(e))

    def test_start_other_stage_than_cursor(self):
        self.new()
        self.refused(ops.append, self.w, "T1", "stage.started", {
            "stage": "plan", "attempt": 1, "round": 1, "session": "continue",
            "worker": "fb-w1", "stamp": {"home": "x"}})

    def test_done_when_not_running(self):
        self.new()
        self.refused(ops.stage_done, self.w, "T1")

    def test_start_needs_worker(self):
        self.new(worker=None)
        self.refused(ops.stage_start, self.m, "T1")

    def test_other_worker_refused(self):
        self.new()
        other = h.ctx(self.root, self.cfg, {"kind": "worker", "id": "fb-w2"})
        self.refused(ops.stage_start, other, "T1")

    def test_human_only_on_agent_channel(self):
        self.to_plan_gate()
        for c in (self.m, h.ctx(self.root, self.cfg, h.HUMAN, channel="agent")):
            self.refused(ops.append, c, "T1", "gate.answered",
                         {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})

    def test_ship_before_end(self):
        self.new()
        self.refused(ops.task_ship, self.m, "T1")

    def test_close_before_end(self):
        self.new()
        self.refused(ops.task_close, self.m, "T1", reason="done")

    def test_round_from_ready(self):
        self.new()
        self.refused(ops.round_start, self.m, "T1", reason="r", source="review")

    def test_unknown_type_refused(self):
        self.new()
        with self.assertRaises(Refused):
            ops.append(self.m, "T1", "task.teleported", {})

    def test_evidence_outside_running(self):
        self.new()
        self.refused(ops.append, self.w, "T1", "evidence.added", {
            "stage": "understand", "attempt": 1, "path": "x", "sha256": "0" * 64, "bytes": 1,
            "kind": "check", "check": "tests", "result": "pass", "stamp": {}})

    def test_unblock_needs_answers(self):
        self.new()
        ops.stage_start(self.w, "T1")
        ops.append(self.w, "T1", "question.asked",
                   {"n": 1, "text": "which?", "options": ["a", "b"], "recommendation": "a"})
        ops.stage_block(self.w, "T1", reason="need answer", questions=[1])
        self.assertEqual(ops.load(self.m, "T1")["state"], "blocked")
        self.refused(ops.stage_unblock, self.w, "T1", answer_refs=[])
        ops.append(self.hu, "T1", "question.answered", {"n": 1, "answer": "a", "relayed": False})
        ops.stage_unblock(self.w, "T1", answer_refs=[1])
        self.assertEqual(ops.load(self.m, "T1")["state"], "running")

    def test_lowering_is_human_only_and_raise_capped(self):
        self.new(level="L3")
        self.refused(ops.append, self.m, "T1", "level.lowered",
                     {"from": "L3", "to": "L2", "reason": "x"})
        self.refused(ops.append, self.m, "T1", "level.raised",
                     {"from": "L3", "to": "L4", "reason": "x"})

    def test_back_to_later_stage_refused(self):
        self.to_plan_gate()
        self.refused(ops.append, self.hu, "T1", "gate.answered",
                     {"gate": "plan", "answer": "back", "back_to": "test", "comment": "",
                      "stamp": {}})

    def test_closed_allows_only_notes(self):
        self.new()
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "no longer needed"})
        st = ops.load(self.m, "T1")
        self.assertEqual((st["state"], st["resolution"]), ("closed", "cancelled"))
        self.refused(ops.stage_start, self.w, "T1")
        self.refused(ops.append, self.m, "T1", "question.asked",
                     {"n": 1, "text": "?", "options": [], "recommendation": ""})
        ops.append(self.m, "T1", "note.added", {"kind": "note", "text": "after close"})

    def test_superseded_not_reopened(self):
        self.new()
        ops.append(self.hu, "T1", "task.closed",
                   {"resolution": "superseded", "reason": "dup", "superseded_by": "T2",
                    "stamp": None})
        self.refused(ops.append, self.hu, "T1", "task.reopened",
                     {"round": 2, "entry_stage": "execute", "repos": self.repos, "reason": "x"})

    def test_config_change_blocks_state_changes_not_notes(self):
        self.new()
        changed = copy.deepcopy(self.cfg)
        changed["session"] = "fresh"
        w2 = h.ctx(self.root, changed, h.WORKER)
        e = self.refused(ops.stage_start, w2, "T1")
        self.assertIn("config", str(e))
        ops.append(w2, "T1", "note.added", {"kind": "note", "text": "still fine"})

    def test_cancel_request_is_not_cancel(self):
        self.new()
        ops.cancel_request(self.w, "T1", reason="stuck")
        self.assertEqual(ops.load(self.m, "T1")["state"], "ready")
        self.refused(ops.append, self.m, "T1", "task.cancelled", {"reason": "x"})

    def test_repos_change_rules(self):
        self.new()
        ops.stage_start(self.w, "T1")
        self.refused(ops.append, self.m, "T1", "task.repos_changed",
                     {"repos": self.repos, "reason": "x"})
        ops.attempt_abort(self.m, "T1", reason="test")
        extra = dict(self.repos[0], id="other")
        self.refused(ops.append, self.m, "T1", "task.repos_changed",
                     {"repos": [extra, self.repos[0]], "reason": "home must stay first"})
        ops.append(self.m, "T1", "task.repos_changed",
                   {"repos": [self.repos[0], extra], "reason": "second repo"})
        self.assertEqual([r["id"] for r in ops.load(self.m, "T1")["repos"]], ["home", "other"])

    def test_stale_yes_refuses_start_and_rerequests(self):
        self.to_plan_gate()
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})
        self.assertEqual(ops.load(self.m, "T1")["state"], "ready")
        h.edit(self.root, "# edit after yes")
        n = self.count()
        with self.assertRaises(Refused):
            ops.stage_start(self.w, "T1")
        evs = h.read_events(self.root, "T1")
        self.assertEqual(len(evs), n + 1)
        self.assertEqual(evs[-1]["type"], "gate.requested")
        self.assertEqual(evs[-1]["data"]["resume_cursor"], "execute")
        self.assertEqual(ops.load(self.m, "T1")["state"], "gate")

    def test_gate_yes_needs_requires(self):
        self.to_plan_gate()
        st = ops.load(self.m, "T1")
        plan = os.path.join(self.root, ".flowbook/records/tasks/T1/evidence/plan-1/PLAN.md")
        with open(plan, "w") as f:
            f.write("changed by hand")
        e = self.refused(ops.append, self.hu, "T1", "gate.answered",
                         {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})
        self.assertIn("plan:PLAN.md", str(e))
        self.assertEqual(st["state"], "gate")


class Abort(Base):
    def test_abort_running_then_new_attempt(self):
        self.new()
        ops.stage_start(self.w, "T1")
        ops.attempt_abort(self.m, "T1", reason="worker_lost")
        st = ops.load(self.m, "T1")
        self.assertEqual((st["state"], st["cursor_stage"]), ("ready", "understand"))
        ev = ops.stage_start(self.w, "T1")
        self.assertEqual(ev["data"]["attempt"], 2)

    def test_abort_blocked(self):
        self.new()
        ops.stage_start(self.w, "T1")
        ops.stage_block(self.w, "T1", reason="r", questions=[])
        ops.attempt_abort(self.m, "T1", reason="worker_lost")
        self.assertEqual(ops.load(self.m, "T1")["state"], "ready")

    def test_abort_refused_when_nothing_runs(self):
        self.new()
        self.refused(ops.attempt_abort, self.m, "T1", reason="x")

    def test_worker_cannot_abort(self):
        self.new()
        ops.stage_start(self.w, "T1")
        self.refused(ops.attempt_abort, self.w, "T1", reason="x")


class Contract(Base):
    def test_missing_output_records_contract_failed(self):
        self.new()
        h.run_stage(self.root, self.cfg, "T1", self.w)
        ops.stage_start(self.w, "T1")
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1, {})
        with self.assertRaises(ops.ContractFailed) as cm:
            ops.stage_done(self.w, "T1")
        self.assertIn("PLAN.md", cm.exception.missing)
        evs = h.read_events(self.root, "T1")
        self.assertEqual(evs[-1]["type"], "contract.failed")
        self.assertEqual(ops.load(self.m, "T1")["state"], "running")

    def test_missing_check_and_handoff_field(self):
        cfg = self.cfg
        self.new()
        for _ in range(4):
            ops.stage_start(self.w, "T1")
            st = ops.load(self.m, "T1")
            stage, att = st["running"]["stage"], st["running"]["attempt"]
            files = {"PLAN.md": "p", "review-findings.md": "r"}
            h.write_stage_files(self.root, cfg, "T1", stage, att, files)
            ops.stage_done(self.w, "T1")
            if ops.load(self.m, "T1")["state"] == "gate":
                ops.append(self.hu, "T1", "gate.answered",
                           {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})
        # now at `test`, which declares check `tests`
        self.assertEqual(ops.load(self.m, "T1")["cursor_stage"], "test")
        ops.stage_start(self.w, "T1")
        d = h.write_stage_files(self.root, cfg, "T1", "test", 1, {})
        with open(os.path.join(d, "handoff.md"), "w") as f:
            f.write("## Status\ndone\n\n## Done\n\n## Next\nx\n")
        with self.assertRaises(ops.ContractFailed) as cm:
            ops.stage_done(self.w, "T1")
        self.assertIn("check:tests", cm.exception.missing)
        self.assertIn("handoff:Done", cm.exception.missing)


if __name__ == "__main__":
    unittest.main()
