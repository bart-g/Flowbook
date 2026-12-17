"""T08 AC5: spec §10 C6, every evidence file's SHA-256 matches its event (`evidence.verify_records`)."""

import copy
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import evidence, ops  # noqa: E402


class C6(unittest.TestCase):
    config = None

    def setUp(self):
        self.p = h.TempProject(self.config)
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        self.rec = os.path.join(self.root, ".flowbook/records")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def task_file(self, rel):
        return os.path.join(self.rec, "tasks/T1", rel)

    def some_evidence(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        h.run_stage(self.root, self.cfg, "T1", self.w, checks={"tests": "pass"})
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "plan"})

    def test_no_records_no_problems(self):
        self.assertEqual(evidence.verify_records(os.path.join(self.root, "nowhere")), [])

    def test_clean_record_has_no_problems(self):
        self.some_evidence()
        self.assertEqual(evidence.verify_records(self.rec), [])
        self.assertEqual(evidence.verify_records(Path(self.rec)), [])

    def test_changed_file_is_a_mismatch(self):
        self.some_evidence()
        with open(self.task_file("evidence/plan-1/PLAN.md"), "w") as f:
            f.write("edited by hand")
        probs = evidence.verify_records(self.rec)
        self.assertEqual([p.code for p in probs], ["C6.mismatch"])
        self.assertIn("T1", probs[0].where)
        self.assertIn("evidence/plan-1/PLAN.md", probs[0].where)
        self.assertEqual(probs[0].severity, "error")

    def test_removed_file_is_missing(self):
        self.some_evidence()
        os.remove(self.task_file("evidence/understand-1/tests.log"))
        probs = evidence.verify_records(self.rec)
        self.assertEqual([p.code for p in probs], ["C6.missing"])
        self.assertIn("evidence/understand-1/tests.log", probs[0].where)

    def test_torn_line_is_left_to_c1(self):
        self.some_evidence()
        with open(self.task_file("events.jsonl"), "ab") as f:
            f.write(b'{"type": "evidence.added", "da')
        self.assertEqual(evidence.verify_records(self.rec), [])

    def add_event(self, data):
        """Append one sealed evidence.added line (a hand-made record, as an attacker would)."""
        evs = h.read_events(self.root, "T1", self.cfg)
        last = evs[-1]
        body = {"v": last["v"], "seq": last["seq"] + 1, "ts": last["ts"], "task": "T1",
                "type": "evidence.added", "actor": dict(E.CLI_ACTOR), "channel": "agent",
                "data": data}
        with open(self.task_file("events.jsonl"), "ab") as f:
            f.write(E.line(E.seal(body, last["hash"])))

    def test_path_outside_the_task_folder_is_refused(self):
        """Review finding 4: C6 never hashes a file outside the task folder."""
        self.some_evidence()
        outside = os.path.join(self.root, "app.py")
        with open(outside) as f:
            sha = h.sha256_text(f.read())
        for path in (outside, "../../../app.py"):
            self.add_event({"stage": "plan", "attempt": 1, "path": path, "sha256": sha})
        probs = evidence.verify_records(self.rec)
        self.assertEqual([p.code for p in probs], ["C6.bad_path", "C6.bad_path"])

    def test_incomplete_last_batch_is_left_to_repair(self):
        """Review finding 5: C6 reads the record as the writer does (Records.parse)."""
        self.some_evidence()
        evs = h.read_events(self.root, "T1", self.cfg)
        last = evs[-1]
        body = {"v": last["v"], "seq": last["seq"] + 1, "ts": last["ts"], "task": "T1",
                "type": "evidence.added", "actor": dict(E.CLI_ACTOR), "channel": "agent",
                "data": {"stage": "plan", "attempt": 1, "path": "evidence/x/never.txt",
                         "sha256": "0" * 64},
                "batch": {"first": last["seq"] + 1, "n": 2}}
        with open(self.task_file("events.jsonl"), "ab") as f:
            f.write(E.line(E.seal(body, last["hash"])))
        self.assertEqual(evidence.verify_records(self.rec), [])


TASK_ROOT = copy.deepcopy(h.EXAMPLE_CONFIG)
TASK_ROOT["flows"]["task"]["stages"][1]["outputs"].append(
    {"path": "summary.md", "at": "task", "required": True})


class C6TaskRoot(C6):
    """A task-root output written again by a later attempt: only the latest event counts."""
    config = TASK_ROOT

    def test_rewritten_task_root_output_judged_by_latest_event(self):
        h.new_task(self.m, "T1", self.repos, level="L2")
        h.run_stage(self.root, self.cfg, "T1", self.w)
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "p1", "summary.md": "v1"})
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "plan", "answer": "changes", "comment": "again", "stamp": {}})
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "p2", "summary.md": "v2"})
        self.assertEqual(evidence.verify_records(self.rec), [])
        with open(self.task_file("summary.md"), "w") as f:
            f.write("v1")                      # matches the old event only
        self.assertEqual([p.code for p in evidence.verify_records(self.rec)], ["C6.mismatch"])

    def some_evidence(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        h.run_stage(self.root, self.cfg, "T1", self.w, checks={"tests": "pass"})
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "plan", "summary.md": "x"})


if __name__ == "__main__":
    unittest.main()
