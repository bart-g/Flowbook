"""T08 AC4: a caller-supplied hash or stamp is never trusted anywhere in the evidence path."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops, stamp  # noqa: E402
from flowbook.machine import Refused  # noqa: E402

FAKE = {"home": "0" * 40}


class Trust(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def events(self):
        return h.read_events(self.root, "T1")

    def now(self):
        return stamp.compute(self.repos)

    def test_append_refuses_stage_done(self):
        """Reproduced hole: stage.done through append recorded the caller's output sha256."""
        h.new_task(self.m, "T1", self.repos, level="L1")
        h.run_stage(self.root, self.cfg, "T1", self.w)
        ops.stage_start(self.w, "T1")
        n = len(self.events())
        with self.assertRaises(Refused) as cm:
            ops.append(self.w, "T1", "stage.done", {
                "stage": "plan", "attempt": 1, "status": "done",
                "handoff": {"done": "x", "next": "y"},
                "outputs": [{"path": "PLAN.md", "sha256": "f" * 64}], "stamp": FAKE})
        self.assertIn("stage_done", str(cm.exception))
        self.assertEqual(len(self.events()), n)

    def test_append_replaces_a_given_stage_started_stamp(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        evs = ops.append(self.w, "T1", "stage.started", {
            "stage": "understand", "attempt": 1, "round": 1, "session": "continue",
            "worker": "fb-w1", "stamp": FAKE})
        self.assertEqual(evs[-1]["data"]["stamp"], self.now())

    def to_end(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        h.run_stage(self.root, self.cfg, "T1", self.w)
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "p"})
        h.run_stage(self.root, self.cfg, "T1", self.w)
        h.run_stage(self.root, self.cfg, "T1", self.w, {"review-findings.md": "r"})
        h.run_stage(self.root, self.cfg, "T1", self.w, checks={"tests": "pass"})
        h.run_stage(self.root, self.cfg, "T1", self.w, {"change.md": "c"})
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "ship", "answer": "yes", "comment": "", "stamp": {}})

    def test_append_replaces_a_given_ship_stamp(self):
        self.to_end()
        evs = ops.append(self.m, "T1", "task.shipped", {"stamp": FAKE, "links": []})
        self.assertEqual(evs[-1]["data"]["stamp"], self.now())

    def test_append_replaces_a_given_close_stamp(self):
        self.to_end()
        evs = ops.append(self.m, "T1", "task.closed",
                         {"resolution": "done", "reason": "x", "stamp": FAKE})
        self.assertEqual(evs[-1]["data"]["stamp"], self.now())

    def test_record_evidence_checks_result(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        ops.stage_start(self.w, "T1")
        d = h.staging_dir(self.root, self.cfg, "T1", "understand", 1)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "t.log"), "w") as f:
            f.write("x\n")
        for check, result in (("tests", "maybe"), ("tests", None), (None, "pass")):
            with self.assertRaises(Refused, msg=(check, result)):
                ops.record_evidence(self.w, "T1", "t.log", kind="check", check=check,
                                    result=result)
        self.assertEqual(self.events()[-1]["type"], "stage.started")

    def test_kind_and_check_must_agree_and_external_waits(self):
        """Review findings 1 and 2: kind check needs a check name; a check name needs kind check;
        kind external is refused until the spec says where it lives outside git (§4.3)."""
        h.new_task(self.m, "T1", self.repos, level="L1")
        ops.stage_start(self.w, "T1")
        d = h.staging_dir(self.root, self.cfg, "T1", "understand", 1)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "t.log"), "w") as f:
            f.write("x\n")
        for kind, check, result in (("check", None, None), ("log", "tests", "pass"),
                                    ("output", "tests", "pass"), ("external", None, None)):
            with self.assertRaises(Refused, msg=kind):
                ops.record_evidence(self.w, "T1", "t.log", kind=kind, check=check,
                                    result=result)
        self.assertEqual(self.events()[-1]["type"], "stage.started")


if __name__ == "__main__":
    unittest.main()
