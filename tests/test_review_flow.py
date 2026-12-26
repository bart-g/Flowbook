"""T19: the shipped `review` flow, run on the shipped config through the real CLI.

Read only (M2-18, M2-21), the gates `findings` and `respond` at every level, drafts in the outbox,
and follow-up rounds from `context` (M2-22).
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import cli, config  # noqa: E402

FILES = {"context": {"context.md": "facts\n"}, "review": {"findings.md": "F1\n"},
         "drafts": {"drafts.md": "1: F1\n", "f1.md": "Please check the range.\n"},
         "post": {}, "evidence": {"EVIDENCE.md": "met\n"}}


def shipped_config():
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        assert cli.main(["init", "--dir", tmp, "--write"]) == 0
        return config.load_config(tmp)


class Flow(hh.Base):
    FLOW = "review"

    def config(self):
        return shipped_config()

    def ok(self, *argv, actor="worker:fb-w1"):
        code, out, err = self.cli(argv, actor=actor)
        self.assertEqual(code, 0, f"{argv}: {out}{err}")
        return out

    def view(self):
        return json.loads(self.ok("task", "status", "T1", "--json"))

    def at(self):
        v = self.view()
        return v["state"], v["cursor"], v["pending_gates"]

    def stage(self, name, attempt=1, draft=False):
        self.ok("stage", "start", "T1")
        self.assertEqual(self.view()["running"], {"stage": name, "attempt": attempt})
        h.write_stage_files(self.root, self.cfg, "T1", name, attempt, FILES[name])
        if draft:
            self.ok("record", "draft", "T1", f"{name}-{attempt}/f1.md", "--target",
                    "change-request-comment")
        self.ok("stage", "done", "T1")

    def approve(self, gate):
        code, out, err = self.human("approve", "T1", gate)
        self.assertEqual(code, 0, out + err)

    def whole_round(self, n=1):
        self.stage("context", n)
        self.stage("review", n)
        self.assertEqual(self.at(), ("gate", "drafts", ["findings"]))
        self.approve("findings")
        self.stage("drafts", n, draft=True)
        self.assertEqual(self.at(), ("gate", "post", ["respond"]))
        self.approve("respond")
        self.stage("post", n)
        self.stage("evidence", n)
        self.assertEqual(self.at(), ("ready", None, []))

    def drafts(self):
        return {n: d["state"] for n, d in self.state()["outbox"].items()}


class Rounds(Flow):
    def test_ship_then_a_follow_up_round_from_context(self):
        self.whole_round()
        self.assertEqual(self.drafts(), {"1": "drafted"})        # a gate yes approves no draft
        self.assertEqual(self.human("post", "T1", "1")[0], 0)
        self.ok("task", "ship", "T1", actor="manager:mgr")
        h.edit(self.root, "# the author's new version")          # brought in between the rounds
        self.ok("task", "round", "T1", "--reason", "new version", "--source", "author",
                actor="manager:mgr")
        self.assertEqual((self.at(), self.view()["round"]), (("ready", "context", []), 2))
        self.whole_round(2)
        self.assertEqual(self.drafts(), {"1": "approved", "2": "drafted"})
        self.assertTrue(os.path.isfile(os.path.join(
            self.root, ".flowbook/records/tasks/T1/outbox/2.md")))


class L1(Flow):
    LEVEL = "L1"

    def test_both_gates(self):
        self.whole_round()


class L3(L1):
    LEVEL = "L3"


class Answers(Flow):
    def test_changes_at_respond_runs_drafts_again(self):
        self.stage("context")
        self.stage("review")
        self.approve("findings")
        self.stage("drafts", draft=True)
        code, out, err = self.human("changes", "T1", "respond", "--comment", "shorter")
        self.assertEqual(code, 0, out + err)
        self.stage("drafts", 2, draft=True)
        self.assertEqual(self.drafts(), {"1": "drafted", "2": "drafted"})   # a new number
        self.assertEqual(self.at(), ("gate", "post", ["respond"]))


class ReadOnly(Flow):
    def test_status_says_read_only_through_the_whole_flow(self):
        self.assertIs(self.view()["read_only"], True)
        self.ok("stage", "start", "T1")
        self.assertIs(self.view()["read_only"], True)
        self.ok("stage", "abort", "T1", "--reason", "x", actor="manager:mgr")
        self.whole_round_from_second_attempt()
        self.assertIs(self.view()["read_only"], True)            # at the end of the flow too

    def whole_round_from_second_attempt(self):
        self.stage("context", 2)
        self.stage("review")
        self.approve("findings")
        self.stage("drafts")
        self.approve("respond")
        self.stage("post")
        self.stage("evidence")

    def test_stage_done_refuses_a_changed_worktree(self):
        self.ok("stage", "start", "T1")
        h.write_stage_files(self.root, self.cfg, "T1", "context", 1, FILES["context"])
        h.edit(self.root, "# fixed it myself")
        code, out, err = self.cli(["stage", "done", "T1"], actor="worker:fb-w1")
        self.assertEqual(code, 2)
        self.assertIn("read_only stage changed the worktree", out + err)
        self.assertEqual(self.view()["state"], "running")


class ReadOnlyInOtherFlows(Flow):
    FLOW = "task"

    def test_follows_the_stage(self):
        self.assertIs(self.view()["read_only"], True)            # understand
        FILES_ = {"understand": {"context.md": "x"}, "plan": {"PLAN.md": "x"}}
        for name in ("understand", "plan"):
            self.ok("stage", "start", "T1")
            h.write_stage_files(self.root, self.cfg, "T1", name, 1, FILES_[name])
            self.ok("stage", "done", "T1")
        self.approve("plan")
        self.assertIs(self.view()["read_only"], False)           # execute is next
        self.ok("stage", "start", "T1")
        self.assertIs(self.view()["read_only"], False)


if __name__ == "__main__":
    unittest.main()
