"""T07 AC1d, AC2e: "a content change after a yes asks again" (spec §6.1 rebind, §8.2 "Stale yes",
§2.3 "Human channel and the lock", §6.5 "Final gate")."""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import machine as M  # noqa: E402
from flowbook import ops  # noqa: E402


class ContentChangeAfterYes(hh.Base):
    def test_content_change_after_a_yes_asks_again(self):
        """AC1d, clause 4, word for word."""
        self.to_plan_gate()
        code, _, err = self.human("approve", "T1")
        self.assertEqual(code, 0, err)
        h.edit(self.root, "# changed after the yes")
        with self.assertRaises(M.StaleYes):
            ops.stage_start(self.w, "T1")
        st = self.state()
        self.assertEqual((st["state"], sorted(st["pending"])), ("gate", ["plan"]))
        req = self.events()[-1]
        self.assertEqual((req["type"], req["data"]["gate"], req["data"]["resume_cursor"]),
                         ("gate.requested", "plan", "execute"))
        code, _, err = self.human("approve", "T1")               # asked again: a new yes
        self.assertEqual(code, 0, err)
        ops.stage_start(self.w, "T1")
        self.assertEqual(self.state()["state"], "running")

    def test_change_between_the_prompt_and_the_write_is_refused(self):
        """The tty challenge runs before the lock; under the lock the answer is checked against
        the state at that moment (§2.3). A change while the human types is refused."""
        self.to_plan_gate()

        def typed(challenge):
            h.edit(self.root, "# changed while the human was typing")
            return challenge
        before = self.raw_records()
        code, _, err = self.human("approve", "T1", term=hh.FakeTerminal(typed))
        self.assertEqual(code, 2, err)
        self.assertIn("changed", err)
        self.assertIn("again", err)
        self.assertEqual(self.raw_records(), before)

    def test_preview_shows_the_stamp_the_yes_is_bound_to(self):
        from flowbook import stamp
        self.to_plan_gate()
        cur = stamp.short(stamp.compute(self.repos))
        self.human("approve", "T1")
        self.assertIn(cur, self.term.text())
        self.assertEqual(self.events()[-1]["data"]["stamp"], stamp.compute(self.repos))

    def test_draft_changed_between_the_prompt_and_the_write_is_refused(self):
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d)
        with open(os.path.join(d, "a.md"), "w") as f:
            f.write("one\n")
        from flowbook import outbox
        outbox.add(self.m, "T1", "a.md", "c")

        def typed(challenge):
            with open(os.path.join(self.root, ".flowbook/records/tasks/T1/outbox/1.md"),
                      "a") as f:
                f.write("edited\n")
            return challenge
        code, _, err = self.human("post", "T1", "1", term=hh.FakeTerminal(typed))
        self.assertEqual(code, 2, err)
        self.assertEqual(self.state()["outbox"]["1"]["state"], "drafted")


class FinalGate(hh.Base):
    LEVEL = "L1"

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["flows"]["task"]["gates"]["ship"]["label"] = "MR"
        return cfg

    def test_ship_needs_the_stamp_of_the_final_yes(self):
        for files in (None, {"PLAN.md": "p"}, None, {"review-findings.md": "r"}):
            self.go(files)
        self.go(checks={"tests": "pass"})                         # test
        self.go({"change.md": "c"})                               # confirm -> gate ship (MR)
        with open(os.path.join(self.root, ".flowbook/records/tasks/T1/task.md")) as f:
            self.assertIn("GATE MR", f.read())
        code, _, err = self.human("approve", "T1")
        self.assertEqual(code, 0, err)
        self.assertIn("MR", self.term.text())
        h.edit(self.root, "# after the final yes")
        with self.assertRaisesRegex(M.Refused, "final"):
            ops.task_ship(self.m, "T1")


if __name__ == "__main__":
    unittest.main()
