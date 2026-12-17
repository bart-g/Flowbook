"""HRD review round 3. S8: `check` uses the real test (what git would store against the disk), so
any attribute that rewrites a file is reported. N11: a task id must match the folder name exactly;
on a file system that ignores case, `t1` must not write into T1."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
import test_core_hardening_post as post  # noqa: E402
from flowbook import invariants  # noqa: E402


class RewritingAttribute(post.Base):
    """S8: `text` or `crlf` in the records repo. Writes fail (the post-condition); `check` says so."""

    def test_check_reports_what_git_would_rewrite(self):
        for attr in ("* text", "* crlf", "* text=auto"):
            with self.subTest(attr=attr):
                self.setUp()
                with open(os.path.join(self.rec.path, ".git", "info", "attributes"), "w") as f:
                    f.write(attr + "\n")
                os.makedirs(os.path.join(self.rec.task_dir("T1"), "evidence"))
                with open(os.path.join(self.rec.task_dir("T1"), "evidence", "c.txt"), "wb") as f:
                    f.write(b"one\r\ntwo\r\n")
                found = [x for x in self.all_checks() if x.startswith("ERROR C10.layout")]
                self.assertTrue([x for x in found if "tasks/T1/evidence/c.txt" in x], found)

    def test_no_alarm_for_a_plain_new_file(self):
        with open(os.path.join(self.rec.task_dir("T1"), "x.txt"), "wb") as f:
            f.write(b"one\r\ntwo\r\n")
        self.assertEqual(post.check_codes(self.all_checks()), [])


def ignores_case(path):
    probe = os.path.join(path, "Case-Probe")
    open(probe, "w").close()
    try:
        return os.path.exists(os.path.join(path, "case-probe"))
    finally:
        os.remove(probe)


class TaskIdCase(hh.Base):
    """N11: every verb that takes a task id."""
    NOTIFY = True

    def setUp(self):
        super().setUp()
        if not ignores_case(os.path.dirname(self.root)):
            self.skipTest("the file system tells case apart; the case cannot happen here")
        self.go()                                   # understand: T1 has a running attempt next
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1, {"PLAN.md": "p", "d.md": "d"})

    def test_every_verb_refuses_and_names_the_task(self):
        repo = ",".join(f"{k}={v}" for k, v in self.repos[0].items())
        verbs = [
            ["task", "show", "t1"], ["task", "status", "t1"], ["task", "ship", "t1"],
            ["task", "round", "t1", "--reason", "r", "--source", "s"],
            ["task", "close", "t1", "--reason", "r"], ["task", "cancel", "t1", "--reason", "r"],
            ["task", "new", "t1", "--title", "x", "--flow", "task", "--goal", "g",
             "--output", "o", "--repo", repo],
            ["stage", "start", "t1"], ["stage", "start", "t1", "--again"], ["stage", "done", "t1"],
            ["stage", "block", "t1", "--reason", "r"], ["stage", "unblock", "t1"],
            ["stage", "abort", "t1", "--reason", "r"],
            ["record", "evidence", "t1", "PLAN.md", "--kind", "output"],
            ["record", "draft", "t1", "d.md", "--target", "x"],
            ["record", "raise", "t1", "--to", "L3", "--reason", "r"],
            ["record", "approval", "cancel", "t1", "--reason", "r"],
            ["render", "task", "t1"], ["render", "task", "t1", "--stdout"],
        ]
        before = self.raw_records()
        for argv in verbs:
            with self.subTest(argv=" ".join(argv[:3])):
                code, out, err = self.cli(argv, actor="manager:mgr")
                self.assertEqual(code, 2, out + err)
                self.assertEqual(len(err.splitlines()), 1, err)
                self.assertIn("did you mean T1", err)
        for kind in (["cancel", "t1", "--reason", "r"], ["answer", "t1", "1", "yes"]):
            with self.subTest(argv="human " + kind[0]):
                code, out, err = self.human(*kind)
                self.assertEqual(code, 2, out + err)
                self.assertIn("did you mean T1", err)
        self.assertEqual(self.raw_records(), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".flowbook/records/tasks/t1")) and
                         "t1" in os.listdir(os.path.join(self.root, ".flowbook/records/tasks")))
        self.assertEqual([p.code for p in invariants.check_c3(self.root, self.cfg)], [])

    def test_the_real_id_still_works(self):
        code, out, err = self.cli(["task", "status", "T1"], actor="manager:mgr")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
