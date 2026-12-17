"""HRD, the findings of the independent review. S1: git index tricks cannot hide or cut a log.
S2: a loss between step 2 and the commit is not committed. S3: the board names a deleted task.
S4: an unreadable config snapshot is a message, not a crash. N4: no repair hint for the board
while a task is held back."""

import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
import test_core_hardening as t  # noqa: E402
from flowbook import board, invariants, records  # noqa: E402

LOG = "tasks/T1/events.jsonl"


class IndexTricks(t.Base):
    def flag(self, *flags, path=LOG):
        for f in flags:
            h.git(self.rec.path, "update-index", f, path)

    FLAGS = (("--skip-worktree",), ("--assume-unchanged",),
             ("--skip-worktree", "--assume-unchanged"))

    def test_flags_do_not_hide_events_from_the_commit(self):
        for flags in self.FLAGS:
            for writer in ("T1", "T2"):
                with self.subTest(flags=flags, writer=writer):
                    self.setUp()
                    old = self.raw("T1")
                    self.flag(*flags)
                    if writer == "T2":          # T1 has events that a killed writer left
                        self.put("T1", self.batch("T1", ["one", "two"]))
                    err = self.note_err(writer)
                    self.assertEqual(self.rec.committed("T1"), self.raw("T1"))
                    self.assertIn("warning", err)
                    self.assertIn(LOG, err)
                    self.assertEqual(self.note_err(writer), "")     # cleared, so said once
                    self.put("T1", old, "wb")                       # the cut is now seen
                    self.assertTrue(self.found(invariants.check_c2))
                    with self.assertRaises(records.RecordError):
                        self.note("T1")

    def test_flags_do_not_hide_a_torn_tail(self):
        self.flag("--skip-worktree")
        self.put("T1", b'{"actor":{"id"')
        self.note_err("T2")
        self.assertEqual(self.types("T1")[-1], "record.repaired")
        self.assertEqual(self.rec.committed("T1"), self.raw("T1"))

    def test_an_index_entry_pointed_at_a_cut_file(self):
        for flags in ((), *self.FLAGS):
            with self.subTest(flags=flags):
                self.setUp()
                full = self.raw("T1")
                blob = subprocess.run(
                    ["git", "-C", self.rec.path, "hash-object", "-w", "--stdin"],
                    input=full.split(b"\n")[0] + b"\n", capture_output=True, check=True)
                h.git(self.rec.path, "update-index", "--cacheinfo",
                      f"100644,{blob.stdout.decode().strip()},{LOG}")
                self.flag(*flags)
                self.note_err("T2")
                self.assertEqual(self.rec.committed("T1"), full)
                self.assertEqual(self.problems(), [])


class LostBeforeTheCommit(t.Base):
    """The log of T1 is fine in step 2 of a write to T2, and lost when step 8 starts."""

    def write_t2(self, meanwhile):
        real = records.Records.commit

        def commit(rec, message, **kw):
            meanwhile()
            return real(rec, message, **kw)
        with mock.patch.object(records.Records, "commit", commit):
            self.note("T2")

    def cut(self):
        self.put("T1", self.raw("T1").split(b"\n")[0] + b"\n", "wb")

    def link(self):
        path = self.rec.events_path("T1")
        os.rename(path, path + ".moved")
        os.symlink(path + ".moved", path)

    def test_the_commit_stops_and_the_files_are_left_alone(self):
        for how, lose in (("deleted", lambda: os.remove(self.rec.events_path("T1"))),
                          ("folder deleted", lambda: shutil.rmtree(self.rec.task_dir("T1"))),
                          ("cut", self.cut), ("link", self.link)):
            with self.subTest(how=how):
                self.setUp()
                head, t1 = h.git(self.rec.path, "rev-parse", "HEAD").stdout, self.raw("T1")
                with self.assertRaisesRegex(records.RecordError, "commit was stopped.*T1"):
                    self.write_t2(lose)
                self.assertEqual(h.git(self.rec.path, "rev-parse", "HEAD").stdout, head)
                self.assertEqual(self.types("T2")[-1], "note.added")    # the event is durable
                if how == "cut":
                    self.assertEqual(self.raw("T1"), t1.split(b"\n")[0] + b"\n")
                self.assertTrue(self.found(invariants.check_c2))
                self.assertIn("T1", self.note_err("T2"))    # the next write holds T1 back
                self.assertEqual(self.rec.committed("T1"), t1)
                self.assertEqual(self.rec.committed("T2"), self.raw("T2"))

    def test_a_flag_set_before_the_commit_stops_it(self):
        with self.assertRaisesRegex(records.RecordError, "commit was stopped.*T2"):
            self.write_t2(lambda: h.git(self.rec.path, "update-index", "--skip-worktree",
                                        "tasks/T2/events.jsonl"))
        self.note_err("T2")
        self.assertEqual(self.rec.committed("T2"), self.raw("T2"))

    def test_an_empty_committed_log_may_go(self):
        # What a killed first write leaves (§2.3 step 2): no event is lost with it.
        self.put("T9", b'{"actor":{"id"')
        self.note("T2")
        self.assertTrue(self.in_head("tasks/T9/events.jsonl"))
        shutil.rmtree(self.rec.task_dir("T9"))
        self.assertEqual(self.note_err("T2"), "")
        self.assertEqual(self.rec.committed("T2"), self.raw("T2"))
        self.assertEqual(self.problems(), [])

    def test_only_staged_logs_are_read(self):
        with mock.patch.object(records.Records, "_blob", autospec=True,
                               side_effect=records.Records._blob) as spy:
            self.note("T2")
        self.assertEqual(spy.call_count, 2)     # T2 before and after, nothing of T1 and T3


class BoardNamesALostTask(t.Base):
    def rows(self):
        with open(board.path(self.rec), encoding="utf-8") as f:
            return [x for x in f.read().splitlines() if x.startswith("| T1 |")]

    def test_deleted_log_or_folder(self):
        for how, lose in (("log", lambda: os.remove(self.rec.events_path("T1"))),
                          ("folder", lambda: shutil.rmtree(self.rec.task_dir("T1")))):
            with self.subTest(how=how):
                self.setUp()
                before = self.rows()
                lose()
                self.note_err("T2")
                self.assertEqual(len(self.rows()), 1)
                self.assertIn("| missing |", self.rows()[0])
                self.assertEqual(self.found(invariants.check_c5), [])
                h.git(self.rec.path, "checkout", "HEAD", "--", "tasks/T1")
                self.note_err("T2")
                self.assertEqual(self.rows(), before)

    def test_a_cut_log_is_still_unreadable(self):
        self.put("T1", self.raw("T1").split(b"\n")[0] + b"\n", "wb")
        self.note_err("T2")
        self.assertIn("| unreadable |", self.rows()[0])


class UnreadableSnapshot(unittest.TestCase):
    """Through real `flowbook` processes."""
    setUp, env, cli, ok = (getattr(t.r.RealCli, n) for n in ("setUp", "env", "cli", "ok"))

    def test_one_line_and_no_traceback(self):
        config = os.path.join(self.rec, "config")
        path = os.path.join(config, os.listdir(config)[0])
        with open(path, "rb") as f:
            good = f.read()
        for how in ("not utf-8", "a directory"):
            with self.subTest(how=how):
                if how == "not utf-8":
                    with open(path, "wb") as f:
                        f.write(good.replace(b"plan", b"pl\xffn", 1))
                else:
                    os.remove(path)
                    os.mkdir(path)
                for argv in (("status", "T1"), ("cancel", "T1", "--reason", "x")):
                    p = self.cli("manager:mgr", "task", *argv)
                    self.assertEqual(p.returncode, 1, p.stderr)
                    self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
                    self.assertIn("flowbook: error: config snapshot", p.stderr)
                p = self.cli("manager:mgr", "check")
                self.assertEqual((p.returncode, p.stderr), (1, ""))
                self.assertIn("ERROR C11.", p.stdout)
                self.assertIn("ERROR C3.unfoldable tasks/T1", p.stdout)


class BoardHint(t.Base):
    def board_problem(self):
        return [x for x in self.found(invariants.check_c5) if "C5.board" in x]

    def test_no_repair_hint_while_a_task_is_held_back(self):
        with open(board.path(self.rec), "a") as f:
            f.write("x\n")
        self.assertIn(t.HINT, self.board_problem()[0])
        self.put("T1", self.raw("T1").split(b"\n")[0] + b"\n", "wb")
        self.assertEqual(len(self.board_problem()), 1)
        self.assertNotIn("repairable", self.board_problem()[0])


if __name__ == "__main__":
    unittest.main()
