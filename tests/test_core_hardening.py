"""HRD (decision M1-21): holes in the records core closed before M2. K1: a deleted log is never
committed. K2: `check` reports half a batch. K3: only a newline ends a line. K4: a changed config
snapshot is not used. K5: the retype preview names a changed brief template."""

import contextlib
import io
import json
import os
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
import test_record_repair_others as r  # noqa: E402
from flowbook import events, invariants, ops, records  # noqa: E402

HINT = "repairable: the next write to any task fixes it"


class Base(r.Base):
    def note_err(self, task):
        """Write a note; return what the command said on stderr."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.note(task)
        return err.getvalue()

    def found(self, check):
        return [str(p) for p in check(self.root, self.cfg)]

    def in_head(self, path):
        return h.git(self.rec.path, "cat-file", "-e", f"HEAD:{path}", check=False).returncode == 0


class LostLog(Base):
    """K1: the log of T1 is committed, then removed or cut by hand."""

    def lose(self, how):
        path, folder = self.rec.events_path("T1"), self.rec.task_dir("T1")
        if how == "file deleted":
            os.remove(path)
        elif how == "folder deleted":
            shutil.rmtree(folder)
        elif how == "all tasks but T2 deleted":
            shutil.rmtree(folder)
            shutil.rmtree(self.rec.task_dir("T3"))
        elif how == "emptied":
            self.put("T1", b"", "wb")
        elif how == "shortened":
            self.put("T1", self.raw("T1").split(b"\n")[0] + b"\n", "wb")
        elif how == "a folder in its place":
            os.remove(path)
            os.makedirs(os.path.join(path, "x"))
        elif how == "a link in its place":
            os.rename(path, path + ".moved")
            os.symlink(path + ".moved", path)
        elif how == "git rm":                   # the deletion is already in the git index
            h.git(self.rec.path, "rm", "-rq", "tasks/T1")
        elif how == "shortened and git add":
            self.put("T1", self.raw("T1").split(b"\n")[0] + b"\n", "wb")
            h.git(self.rec.path, "add", "-A")
        elif how == "task folder is a link":
            away = os.path.join(os.path.dirname(self.root), "away")
            os.rename(folder, away)
            os.symlink(away, folder)

    HOW = ("file deleted", "folder deleted", "all tasks but T2 deleted", "emptied", "shortened",
           "a folder in its place", "a link in its place", "task folder is a link",
           "git rm", "shortened and git add")

    def each(self, test):
        """Run `test` once per way to lose the log, each time in a fresh project."""
        for how in self.HOW:
            with self.subTest(how=how):
                self.setUp()
                self.lose(how)
                test()

    def test_a_write_to_another_task_never_commits_the_loss(self):
        def test():
            head = self.rec.committed("T1")
            for _ in range(2):                      # on every write, not only the first
                err = self.note_err("T2")
                self.assertIn("warning: task T1 is damaged and was left out of the commit", err)
                self.assertEqual(self.rec.committed("T1"), head)
                self.assertTrue(self.in_head("tasks/T1/task.md"))
            self.assertEqual(self.rec.committed("T2"), self.raw("T2"))
        self.each(test)

    def test_a_write_to_that_task_is_refused(self):
        def test():
            for write in (lambda: self.note("T1"), lambda: h.new_task(self.m, "T1", self.repos),
                          lambda: ops.load(self.m, "T1")):
                with self.assertRaisesRegex(records.RecordError, "T1"):
                    write()
        self.each(test)

    def test_check_names_the_task(self):
        def test():
            for _ in range(2):                      # before and after a write to another task
                found = self.found(invariants.check_c2)
                self.assertTrue([x for x in found if x.startswith("ERROR C2.") and "T1" in x], found)
                self.note_err("T2")
        self.each(test)

    def test_render_commands_do_not_commit_the_loss(self):
        os.remove(self.rec.events_path("T1"))
        a = mock.Mock(stdout=False, id="T2")
        for fn in (r.render_board._board, r.render_task._task):
            with mock.patch("builtins.print"):
                fn(self.m, a)
            self.assertTrue(self.rec.committed("T1"))

    def test_a_deletion_that_an_older_flowbook_committed(self):
        good = self.raw("T1")
        shutil.rmtree(self.rec.task_dir("T1"))
        h.git(self.rec.path, "add", "-A")
        h.git(self.rec.path, "commit", "-q", "-m", "T2: note.added")
        self.assertIn("T1", "".join(self.found(invariants.check_c2)))
        with self.assertRaisesRegex(records.RecordError, "T1"):
            h.new_task(self.m, "T1", self.repos)
        self.assertEqual(self.note_err("T2"), "")       # nothing left to hold back
        self.put("T1", good, "wb")                      # a human restores it: it works again
        self.note("T1")
        self.assertEqual(self.problems(), [])

    def test_an_older_copy_put_back_after_a_committed_deletion_is_refused(self):
        self.note("T1")
        older = self.raw("T1").split(b"\n")[0] + b"\n"
        os.remove(self.rec.events_path("T1"))
        h.git(self.rec.path, "commit", "-q", "-am", "T2: note.added")
        self.put("T1", older, "wb")
        with self.assertRaisesRegex(records.RecordError, "T1"):
            self.note("T1")

    def test_restored_from_the_history_it_works_again(self):
        shutil.rmtree(self.rec.task_dir("T1"))
        self.note_err("T2")
        h.git(self.rec.path, "checkout", "HEAD", "--", "tasks/T1")
        self.note("T1")
        self.assertEqual(self.problems(), [])

    def test_evidence_of_a_deleted_folder_stays_in_the_history(self):
        w = h.ctx(self.root, self.cfg, h.WORKER)
        h.run_stage(self.root, self.cfg, "T1", w, {"a.md": "x"})
        shutil.rmtree(self.rec.task_dir("T1"))
        self.note_err("T2")
        self.assertTrue(self.in_head("tasks/T1/evidence/understand-1/a.md"))

    def test_a_task_with_a_longer_name_is_not_held_back(self):
        h.new_task(self.m, "T10", self.repos)
        os.remove(self.rec.events_path("T1"))
        self.put("T10", self.batch("T10", ["x"]))
        self.note_err("T2")
        self.assertEqual(self.rec.committed("T10"), self.raw("T10"))

    def test_a_task_that_never_was_is_still_just_missing(self):
        self.assertFalse(ops.load(self.m, "T9")["exists"])
        with self.assertRaises(ops.Refused):
            self.note("T9")


class LostTaskMd(Base):
    def test_the_next_write_to_another_task_renders_it_again(self):
        path = os.path.join(self.rec.task_dir("T1"), "task.md")
        with open(path, "rb") as f:
            want = f.read()
        os.remove(path)
        c5 = self.found(invariants.check_c5)
        self.assertEqual(len(c5), 1, c5)
        self.assertIn("T1", c5[0])
        self.assertIn(HINT, c5[0])
        self.assertEqual(self.note_err("T2"), "")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), want)
        self.assertTrue(self.in_head("tasks/T1/task.md"))
        self.assertEqual(self.problems(), [])


class LostLogCli(unittest.TestCase):
    """The same through real `flowbook` processes."""
    setUp, env, cli, ok, check = (getattr(r.RealCli, n) for n in
                                  ("setUp", "env", "cli", "ok", "check"))

    def test_delete_then_write_another_task(self):
        os.remove(os.path.join(self.rec, "tasks/T1/events.jsonl"))
        p = self.cli("manager:mgr", "task", "cancel", "T2", "--reason", "x")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("warning: task T1 is damaged and was left out of the commit", p.stderr)
        self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
        self.assertTrue(h.git(self.rec, "show", "HEAD:tasks/T1/events.jsonl").stdout)
        for argv in (("cancel", "T1", "--reason", "x"), ("status", "T1")):
            p = self.cli("manager:mgr", "task", *argv)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("T1", p.stderr)
            self.assertNotIn("Traceback", p.stderr)
        code, errors, _ = self.check()
        self.assertEqual(code, 1)
        self.assertEqual([e.split()[1:3] for e in errors], [["C2.history", "tasks/T1:"]], errors)


class HalfBatch(Base):
    """K2: the cut is exactly at a line end, so every line on its own is good."""

    def test_check_reports_it_and_the_next_write_repairs_it(self):
        data = self.batch("T1", ["one", "two", "three"])
        self.put("T1", data[:data.index(b"\n") + 1])
        c1 = self.found(invariants.check_c1)
        self.assertEqual(len(c1), 1, c1)
        self.assertTrue(c1[0].startswith("ERROR C1.chain T1"), c1)
        self.assertIn(HINT, c1[0])
        self.note("T2")
        self.assertEqual(self.problems(), [])

    def test_only_the_last_newline_is_missing(self):
        self.put("T1", self.batch("T1", ["one"])[:-1])
        c1 = self.found(invariants.check_c1)
        self.assertEqual(len(c1), 1, c1)
        self.assertIn(HINT, c1[0])

    def test_already_committed_half_batch_has_no_hint(self):
        data = self.batch("T1", ["one", "two"])
        self.put("T1", data[:data.index(b"\n") + 1])
        h.git(self.rec.path, "commit", "-q", "-am", "x")
        c1 = self.found(invariants.check_c1)
        self.assertEqual(len(c1), 1, c1)
        self.assertNotIn(HINT, c1[0])
        self.assertIn("already committed", c1[0])


class LineEnds(Base):
    """K3: `str.splitlines` also splits on these; the log's only line end is a newline."""
    CHARS = "\u2028\u2029\u0085\x0b\x0c\x1c\x1d\x1e\r"

    def test_check_accepts_them_in_a_note(self):
        for c in self.CHARS:
            with self.subTest(char=f"U+{ord(c):04X}"):
                self.setUp()
                self.note("T1", f"one{c}two")
                self.assertEqual(h.read_events(self.root, "T1")[-1]["data"]["text"], f"one{c}two")
                self.assertEqual(self.problems(), [])

    def test_the_pinned_version_is_still_read(self):
        h.new_task(self.m, "T4", self.repos, title="one\u2028two")
        for name in os.listdir(os.path.join(self.rec.path, "config")):
            os.remove(os.path.join(self.rec.path, "config", name))
        with open(self.rec.events_path("T4"), "rb") as f:
            only = f.read()
        for t in ("T1", "T2", "T3"):
            shutil.rmtree(self.rec.task_dir(t))
        self.assertIn("\u2028".encode(), only)
        self.assertEqual([p.code for p in invariants.check_c11(self.root, self.cfg)],
                         ["C11.missing"])

    def test_lines_the_writer_refuses_are_reported_not_a_crash(self):
        good = self.raw("T1")
        first, rest = good.split(b"\n", 1)
        for bad in (first + b"\r", b" " + first, b"[]", b"\xff", b'{"a":"\\ud800"}'):
            with self.subTest(line=bad[:20]):
                self.put("T1", bad + b"\n" + rest, "wb")
                found = self.found(invariants.check_c1)
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith("ERROR C1.chain T1"), found)


class ChangedSnapshot(Base):
    """K4: a snapshot is used only when its content has the SHA-256 that is its name."""

    def setUp(self):
        super().setUp()
        self.snap = self.rec.snapshot_path(self.m.version)
        with open(self.snap, "rb") as f:
            self.good = f.read()
        self.fresh = h.ctx(self.root, self.cfg, h.MANAGER)      # nothing read yet

    def change(self, how):
        cfg = json.loads(self.good)
        cfg["flows"]["task"]["gates"] = {}
        data = {"edited": events.canonical(cfg) + b"\n", "not json": b"{", "empty": b"",
                "not text": b"\xff\xfe"}[how]
        with open(self.snap, "wb") as f:
            f.write(data)

    def test_refused_with_a_clear_message_and_nothing_written(self):
        for how in ("edited", "not json", "empty", "not text"):
            with self.subTest(how=how):
                self.change(how)
                before = self.raw("T1")
                for use in (lambda: ops.load(h.ctx(self.root, self.cfg, h.MANAGER), "T1"),
                            lambda: ops.append(h.ctx(self.root, self.cfg, h.MANAGER), "T1",
                                               "note.added", {"kind": "note", "text": "x"})):
                    with self.assertRaisesRegex(records.RecordError,
                                                f"{self.m.version}.*SHA-256.*not used"):
                        use()
                self.assertEqual(self.raw("T1"), before)

    def test_a_new_task_is_not_pinned_to_it(self):
        self.change("edited")
        with self.assertRaisesRegex(records.RecordError, "SHA-256"):
            h.new_task(self.fresh, "T9", self.repos)
        self.assertFalse(os.path.exists(self.rec.events_path("T9")))

    def test_put_back_it_is_used_again(self):
        self.change("edited")
        with open(self.snap, "wb") as f:
            f.write(self.good)
        self.assertTrue(ops.load(self.fresh, "T1")["exists"])

    def test_check_reports_it(self):
        self.change("edited")
        code = [p.code for c in (invariants.check_c3, invariants.check_c11)
                for p in c(self.root, self.cfg)]
        self.assertEqual(code, ["C3.unfoldable"] * 3 + ["C11.mismatch"])


class RetypePreview(hh.Base):
    """K5: as `MigratePreview` in test_brief_pinned.py."""
    NOTIFY = True
    EFFECT = "effect: changes the brief template"

    def config(self):
        cfg = super().config()
        cfg["flows"]["other"] = json.loads(json.dumps(cfg["flows"]["task"]))
        return cfg

    def test_tty(self):
        self.cfg["brief_template"] = "NEW"
        code, _, err = self.human("retype", "T1", "other", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertIn(self.EFFECT, self.term.text())
        self.assertIn("gates that stop applying", self.term.text())

    def test_code_message(self):
        self.cfg["brief_template"] = "NEW"
        code, _, err = self.request("retype", "T1", "other", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertIn(self.EFFECT, self.notified()[-1])

    def test_not_shown_when_the_template_is_the_same(self):
        self.cfg["session"] = "fresh"
        code, _, err = self.human("retype", "T1", "other", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertNotIn("template", self.term.text())


if __name__ == "__main__":
    unittest.main()
