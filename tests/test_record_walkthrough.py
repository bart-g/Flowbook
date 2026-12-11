"""AC6: the T01 walk-throughs W1, W2, W3 as tests. AC1d, AC1e: option C at ship and close.

Steps that use a verb of a later task go through the library here:
- `gate.answered` (W1 #7, #13; W2 #7; W3 #2a, #2b, #4b) waits for T07's `human` verb and its
  tty or code channel. Here the library is called with channel "tty".
- `level.raised` (W3 #1) waits for T07's `record raise` verb.
- `evidence.added` for the `tests` check (W1 #11, W2 #5, W3 #5b) waits for T08's
  `record evidence` verb, which computes the SHA-256 from the file.
Every other step uses the T06 operations (`task new`, `stage start`/`done`, ship, round, close).
"""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops, outbox, stamp  # noqa: E402
from flowbook.machine import Refused  # noqa: E402


class WalkBase(unittest.TestCase):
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

    def st(self):
        return ops.load(self.m, "T1")

    def expect(self, state, cursor):
        s = self.st()
        self.assertEqual((s["state"], s["cursor_stage"]), (state, cursor))

    def stage(self, files=None, checks=None, edit=None):
        ops.stage_start(self.w, "T1")
        if edit:
            h.edit(self.root, edit)
        s = self.st()
        stage, att = s["running"]["stage"], s["running"]["attempt"]
        for name, result in (checks or {}).items():
            h.record_check(self.w, "T1", stage, att, name, result)
        h.write_stage_files(self.root, self.cfg, "T1", stage, att, files)
        return ops.stage_done(self.w, "T1")

    def answer(self, gate, answer, **extra):
        data = {"gate": gate, "answer": answer, "comment": "", "stamp": {}}
        data.update(extra)
        return ops.append(self.hu, "T1", "gate.answered", data)

    def now(self):
        return stamp.compute(self.repos)

    def w1_to_ship(self):
        """W1 steps 1 to 14."""
        h.new_task(self.m, "T1", self.repos, level="L2")                  # 1, 2
        self.expect("ready", "understand")
        self.stage()                                                      # 3, 4
        self.expect("ready", "plan")
        evs = self.stage({"PLAN.md": "plan"})                             # 5, 6
        self.assertEqual(evs[-1]["type"], "gate.requested")
        self.assertEqual(evs[-1]["data"]["resume_cursor"], "execute")
        self.expect("gate", "execute")
        self.answer("plan", "yes")                                        # 7
        self.expect("ready", "execute")
        self.stage(edit="# S1")                                           # 8, 9
        self.s1 = self.now()
        self.expect("ready", "review")
        self.stage({"review-findings.md": "ok"})                          # 10
        self.expect("ready", "test")
        self.stage(checks={"tests": "pass"})                              # 11
        self.expect("ready", "confirm")
        evs = self.stage({"change.md": "change"})                         # 12
        self.assertEqual(evs[-1]["data"]["gate"], "ship")
        self.assertIsNone(evs[-1]["data"]["resume_cursor"])
        self.expect("gate", None)
        self.answer("ship", "yes")                                        # 13
        self.expect("ready", None)
        ops.task_ship(self.m, "T1", links=[{"kind": "change_request", "ref": "cr-1"}])  # 14
        self.expect("shipped", None)
        self.assertEqual(self.st()["shipped_stamp"], self.s1)


class Walkthroughs(WalkBase):
    def test_w1_normal_l2_task(self):
        self.w1_to_ship()
        ops.task_close(self.m, "T1", reason="landed")                     # 15
        s = self.st()
        self.assertEqual((s["state"], s["resolution"]), ("closed", "done"))

    def test_w2_follow_up_round(self):
        self.w1_to_ship()
        ops.round_start(self.m, "T1", reason="review comments", source="cr-1")  # 1
        self.expect("ready", "execute")
        self.assertEqual(self.st()["round"], 2)
        ev = ops.stage_start(self.w, "T1")                               # 2 (no stale-yes test)
        self.assertEqual(ev["data"]["attempt"], 2)
        h.edit(self.root, "# S2")
        h.write_stage_files(self.root, self.cfg, "T1", "execute", 2)
        ops.stage_done(self.w, "T1")                                      # 3
        self.stage({"review-findings.md": "ok 2"})                        # 4
        self.stage(checks={"tests": "pass"})                              # 5
        self.stage({"change.md": "change 2"})                             # 6
        self.expect("gate", None)
        self.answer("ship", "yes")                                        # 7
        ops.task_ship(self.m, "T1", links=[])                             # 8
        self.assertEqual(self.st()["shipped_stamp"], self.now())
        ops.task_close(self.m, "T1", reason="landed")                     # 9
        self.assertEqual(self.st()["state"], "closed")

    def test_w3_raise_after_ship_yes(self):
        self.w1_to_ship()
        evs = ops.append(self.m, "T1", "level.raised",
                         {"from": "L2", "to": "L3", "reason": "touches billing"})   # 1
        self.assertEqual([e["type"] for e in evs], ["level.raised", "gate.requested"])
        self.assertEqual(evs[1]["data"]["gate"], "impl")
        self.assertEqual(evs[1]["data"]["resume_state"], "shipped")
        self.expect("gate", None)
        self.answer("impl", "yes")                                        # 2a
        self.expect("shipped", None)
        ops.task_close(self.m, "T1", reason="landed")                     # 3a
        self.assertEqual(self.st()["state"], "closed")

    def test_w3_raise_after_ship_changes(self):
        self.w1_to_ship()
        ops.append(self.m, "T1", "level.raised", {"from": "L2", "to": "L3", "reason": "x"})
        self.answer("impl", "changes")                                    # 2b
        self.expect("ready", "review")
        self.assertEqual(self.st()["round"], 2)
        evs = self.stage({"review-findings.md": "redo"})                  # 3b
        self.assertEqual(evs[-1]["data"]["gate"], "impl")
        self.assertEqual(evs[-1]["data"]["resume_cursor"], "test")
        self.answer("impl", "yes")                                        # 4b
        self.expect("ready", "test")
        self.stage(checks={"tests": "pass"})                              # 5b
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")
        ops.task_ship(self.m, "T1", links=[])                             # 6b
        ops.task_close(self.m, "T1", reason="landed")
        self.assertEqual(self.st()["state"], "closed")


class OptionC(WalkBase):
    def test_stale_check_from_current_round_blocks_ship_and_close(self):
        """The G1-R1 path: `lint` at S1 in execute, review edits (S2), tests at S2."""
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        self.stage({"PLAN.md": "p"})                                      # L1: no plan gate
        self.stage(checks={"lint": "pass"}, edit="# S1")                  # execute
        self.stage({"review-findings.md": "r"}, edit="# S2")              # review edits code
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")
        n = len(h.read_events(self.root, "T1"))
        with self.assertRaises(Refused) as cm:
            ops.task_ship(self.m, "T1", links=[])
        self.assertIn("lint: stale", str(cm.exception))
        with self.assertRaises(Refused) as cm:
            ops.task_close(self.m, "T1", reason="x")
        self.assertIn("lint: stale", str(cm.exception))
        self.assertEqual(len(h.read_events(self.root, "T1")), n)

    def test_back_answer_lets_rerun_clear_the_stale_check(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        self.stage({"PLAN.md": "p"})
        self.stage(checks={"lint": "pass"}, edit="# S1")
        self.stage({"review-findings.md": "r"}, edit="# S2")
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        self.answer("ship", "back", back_to="execute")
        self.expect("ready", "execute")
        self.stage(checks={"lint": "pass"})
        self.stage({"review-findings.md": "r2"})
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c2"})
        self.answer("ship", "yes")
        ops.task_ship(self.m, "T1", links=[])
        ops.task_close(self.m, "T1", reason="done")
        self.assertEqual(self.st()["state"], "closed")

    def test_edit_after_final_yes_blocks_ship(self):
        self.w1_to_ship_until_yes()
        h.edit(self.root, "# after ship yes")
        with self.assertRaises(Refused) as cm:
            ops.task_ship(self.m, "T1", links=[])
        self.assertIn("final stamp", str(cm.exception))

    def w1_to_ship_until_yes(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        self.stage({"PLAN.md": "p"})
        self.stage(edit="# S1")
        self.stage({"review-findings.md": "r"})
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")

    def test_failed_check_blocks_and_missing_fresh_set(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        self.stage({"PLAN.md": "p"})
        self.stage()
        self.stage({"review-findings.md": "r"})
        self.stage(checks={"tests": "fail"})
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")
        with self.assertRaises(Refused) as cm:
            ops.task_close(self.m, "T1", reason="x")
        self.assertIn("tests: fail", str(cm.exception))

    def test_manager_close_from_shipped_with_changed_worktree_refused(self):
        self.w1_to_ship_until_yes()
        ops.task_ship(self.m, "T1", links=[])
        h.edit(self.root, "# after ship")
        with self.assertRaises(Refused):
            ops.task_close(self.m, "T1", reason="x")
        with self.assertRaises(Refused):          # stamp null only through a human channel
            ops.task_close(self.m, "T1", reason="gone", worktree_gone=True)
        with self.assertRaises(Refused):          # and only when the worktree is really gone
            ops.task_close(self.hu, "T1", reason="gone", worktree_gone=True)
        gone = [dict(self.repos[0], worktree=self.root + "-removed")]
        ops.append(self.m, "T1", "task.repos_changed", {"repos": gone, "reason": "landed"})
        ops.task_close(self.hu, "T1", reason="landed, worktree removed", worktree_gone=True)
        self.assertEqual(self.st()["state"], "closed")

    def test_close_refused_with_open_question_or_draft(self):
        self.w1_to_ship_until_yes()
        ops.task_ship(self.m, "T1", links=[])
        ops.append(self.m, "T1", "question.asked",
                   {"n": 1, "text": "?", "options": [], "recommendation": ""})
        with self.assertRaises(Refused):
            ops.task_close(self.m, "T1", reason="x")
        ops.append(self.m, "T1", "question.answered", {"n": 1, "answer": "a", "relayed": True})
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "c.md"), "w") as f:
            f.write("a comment\n")
        outbox.add(self.m, "T1", "c.md", "comment")   # outbox.drafted only through outbox.add
        with self.assertRaises(Refused):
            ops.task_close(self.m, "T1", reason="x")
        ops.append(self.m, "T1", "outbox.withdrawn", {"n": 1, "reason": "not needed"})
        ops.task_close(self.m, "T1", reason="x")


ENTRY_CONFIG = copy.deepcopy(h.EXAMPLE_CONFIG)
ENTRY_CONFIG["flows"]["task"]["stages"][1]["checks"] = ["plan_lint"]


class FollowUpRoundCloses(WalkBase):
    """AC1e: a check from a stage before `rounds.entry` is in P in a later round."""
    config = ENTRY_CONFIG

    def test_round_two_closes_with_old_check_in_pass_set(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        self.stage({"PLAN.md": "p"}, checks={"plan_lint": "pass"})        # at S0
        self.stage()                                                      # no edit in round 1
        self.stage({"review-findings.md": "r"})
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")
        ops.task_ship(self.m, "T1", links=[])
        ops.round_start(self.m, "T1", reason="review", source="cr")
        self.stage(edit="# S2")                                           # plan_lint now stale
        self.stage({"review-findings.md": "r2"})
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c2"})
        self.answer("ship", "yes")
        ops.task_ship(self.m, "T1", links=[])
        ops.task_close(self.m, "T1", reason="done")
        self.assertEqual(self.st()["state"], "closed")

    def test_old_check_must_still_be_a_pass(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        self.stage()
        ops.stage_start(self.w, "T1")
        h.record_check(self.w, "T1", "plan", 1, "plan_lint", "pass")
        h.record_check(self.w, "T1", "plan", 1, "plan_lint", "fail",      # latest is a fail
                       name="plan_lint-2.log")
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1, {"PLAN.md": "p"})
        ops.stage_done(self.w, "T1")
        for _ in range(3):
            self.stage({"review-findings.md": "r"}, checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        self.answer("ship", "yes")
        with self.assertRaises(Refused) as cm:
            ops.task_ship(self.m, "T1", links=[])
        self.assertIn("plan_lint: fail", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
