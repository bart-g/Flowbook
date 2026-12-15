"""T07 review round 2, R2-S1: a record whose `batch` field does not match its events is reported
by `flowbook check` as a C3 problem; the check does not crash."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import cli, config, events as E, invariants, ops  # noqa: E402
from t05_fixtures import GitFixtureCase, git  # noqa: E402


class BadBatchField(GitFixtureCase):
    def setUp(self):
        super().setUp()
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "init")
        base = subprocess.run(["git", "-C", str(self.project), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        branch = subprocess.run(["git", "-C", str(self.project), "rev-parse", "--abbrev-ref",
                                 "HEAD"], capture_output=True, text=True).stdout.strip()
        self.cfg = config.load_config(self.project)
        c = ops.Context(root=str(self.project), config=self.cfg, actor=h.MANAGER)
        ops.task_new(c, "T1", title="Fixture task", flow="review", goal="g", criteria=["c"],
                     output="o", repos=[{"id": "home", "path": str(self.project),
                                         "worktree": str(self.project), "branch": branch,
                                         "target": branch, "base": base}],
                     level={"proposed": "L2", "chosen": "L2", "reason": "r"})
        path = os.path.join(c.records.events_path("T1"))
        with open(path, "rb") as f:
            evs = [json.loads(x) for x in f.read().splitlines()]
        bad = E.seal({"v": 1, "seq": len(evs) + 1, "ts": "2026-12-14T10:00:00Z", "task": "T1",
                      "type": "note.added", "actor": dict(h.MANAGER), "channel": "agent",
                      "data": {"kind": "note", "text": "t"}, "batch": {"first": 1, "n": 2}},
                     evs[-1]["hash"])
        with open(path, "ab") as f:
            f.write(E.line(bad))
        self.seq = bad["seq"]

    def test_check_verb_reports_c3_and_does_not_crash(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["check", "--dir", str(self.project)])
        text = out.getvalue()
        self.assertNotEqual(code, 0, text)
        self.assertIn("C3.illegal", text)
        self.assertIn("batch", text)

    def test_c3_c4_c12_return_problems(self):
        problems = invariants.check_c3(self.project, self.cfg)
        self.assertEqual([p.code for p in problems], ["C3.illegal"])
        self.assertIn(f"seq {self.seq}", problems[0].message)
        invariants.check_c4(self.project, self.cfg)        # must not raise
        invariants.check_c12(self.project, self.cfg)


if __name__ == "__main__":
    unittest.main()
