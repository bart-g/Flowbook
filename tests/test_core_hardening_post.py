"""HRD review round 2: a post-condition that does not care how git was fooled. After a records
commit, the files that the command wrote or staged are in HEAD byte for byte, or the command fails
loudly and says that the event is on disk but not committed. `check` compares HEAD with the disk
and reports a records repo that cannot commit. Cases: the reviewer's B1, S5, S6, S7, N6, N9."""

import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
import test_core_hardening as t  # noqa: E402
from flowbook import invariants, records  # noqa: E402

LOG = "tasks/T1/events.jsonl"
NOT_COMMITTED = "IS recorded in events.jsonl but NOT committed"


def check_codes(found, severity="ERROR"):
    return [x.split()[1] for x in found if x.startswith(severity + " ")]


class Base(t.Base):
    def all_checks(self):
        return [str(p) for c in (invariants.check_c1, invariants.check_c2, invariants.check_c10)
                for p in c(self.root, self.cfg)]

    def head(self):
        return h.git(self.rec.path, "rev-parse", "HEAD").stdout

    def env(self, **kv):
        p = mock.patch.dict(os.environ, kv)
        p.start()
        self.addCleanup(p.stop)


class CleanFilter(Base):
    """B1: a clean filter makes git see the old log, so a real append is never staged."""

    def hide(self, how):
        n = self.raw("T1").count(b"\n")
        attrs = {"info/attributes": os.path.join(self.rec.path, ".git", "info", "attributes"),
                 "task .gitattributes": os.path.join(self.rec.task_dir("T1"), ".gitattributes")}
        if how == "config in the environment":
            self.env(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="filter.hide.clean",
                     GIT_CONFIG_VALUE_0=f"head -n {n}")
            path = attrs["info/attributes"]
        else:
            h.git(self.rec.path, "config", "filter.hide.clean", f"head -n {n}")
            path = attrs[how]
        with open(path, "w") as f:
            f.write("tasks/T1/events.jsonl filter=hide\n" if how != "task .gitattributes"
                    else "events.jsonl filter=hide\n")

    def test_a_hidden_append_fails_loudly(self):
        for how in ("info/attributes", "task .gitattributes"):
            with self.subTest(how=how):
                self.setUp()
                self.hide(how)
                before = self.raw("T1")
                with self.assertRaisesRegex(records.RecordError, NOT_COMMITTED):
                    self.note("T1")
                self.assertNotEqual(self.raw("T1"), before)         # the event is on disk
                found = self.all_checks()
                self.assertIn("C10.uncommitted", check_codes(found, "WARN"), found)
                self.assertTrue([x for x in found if "T1" in x and "1 event" in x], found)

    def test_check_names_the_filter_also_after_a_cut(self):
        self.hide("info/attributes")
        before = self.raw("T1")
        with self.assertRaises(records.RecordError):
            self.note("T1")
        self.put("T1", before, "wb")                 # the agent cuts the log back
        found = self.all_checks()
        self.assertTrue([x for x in found if x.startswith("ERROR C10.layout")
                         and "tasks/T1/events.jsonl" in x and "filter" in x], found)

    def test_a_filter_in_the_environment_does_not_reach_git(self):
        self.hide("config in the environment")
        self.note("T1")
        self.assertEqual(self.rec.committed("T1"), self.raw("T1"))


class NestedRepo(Base):
    """S5: a git repo inside a task folder."""

    def nest(self, task, commit):
        d = self.rec.task_dir(task)
        os.makedirs(d, exist_ok=True)
        subprocess.run(["git", "init", "-q", d], check=True)
        if commit:
            with open(os.path.join(d, "README"), "w") as f:
                f.write("x")
            h.git(d, "add", "-A")
            h.git(d, "commit", "-q", "-m", "x")

    def test_a_new_task_in_a_nested_repo(self):
        for commit in (True, False):
            with self.subTest(commit=commit):
                self.setUp()
                self.nest("T9", commit)
                with self.assertRaisesRegex(records.RecordError, "NOT committed"):
                    h.new_task(self.m, "T9", self.repos)
                self.assertNotIn("160000", h.git(self.rec.path, "ls-tree", "-r", "HEAD").stdout)
                found = self.all_checks()
                self.assertIn("C10.layout", check_codes(found), found)
                self.assertTrue([x for x in found if "tasks/T9/.git" in x], found)

    def test_a_staged_gitlink_is_refused(self):
        self.nest("T9", True)
        h.git(self.rec.path, "add", "tasks/T9")
        with self.assertRaisesRegex(records.RecordError, "commit was stopped.*tasks/T9"):
            self.note("T2")


class Environment(Base):
    """S6: no GIT_* variable of the caller reaches a records git call."""

    def test_an_object_folder_elsewhere_is_ignored(self):
        os.makedirs(os.path.join(os.path.dirname(self.root), "objs"))
        self.env(GIT_OBJECT_DIRECTORY=os.path.join(os.path.dirname(self.root), "objs"),
                 GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.worktree",
                 GIT_CONFIG_VALUE_0=os.path.dirname(self.root))
        head = self.head()
        self.note("T1")
        self.assertNotEqual(self.head(), head)
        self.assertEqual(self.rec.committed("T1"), self.raw("T1"))

    def test_a_failed_git_commit_is_loud(self):
        real = records.Records._git

        def git(rec, *args, **kw):
            if "commit" in args:
                return subprocess.CompletedProcess(args, 1, "", "fatal: cannot\n")
            return real(rec, *args, **kw)
        with mock.patch.object(records.Records, "_git", git):
            with self.assertRaisesRegex(records.RecordError,
                                        f"T2: note.added {NOT_COMMITTED}.*fatal: cannot.*"
                                        "Do not run the command again"):
                self.note("T2")


class BrokenLayout(Base):
    """S7 and N9: `check` says so when the records repo cannot commit; no traceback."""

    def test_core_worktree(self):
        other = os.path.join(os.path.dirname(self.root), "other")
        os.makedirs(other)
        h.git(self.rec.path, "config", "core.worktree", other)
        with self.assertRaises(records.RecordError):
            self.note("T2")
        self.assertIn("C10.layout", check_codes(self.all_checks()))

    def test_a_git_file_in_place_of_the_folder(self):
        copy = os.path.join(os.path.dirname(self.root), "copy.git")
        shutil.copytree(os.path.join(self.rec.path, ".git"), copy)
        shutil.rmtree(os.path.join(self.rec.path, ".git"))
        with open(os.path.join(self.rec.path, ".git"), "w") as f:
            f.write(f"gitdir: {copy}\n")
        with self.assertRaisesRegex(records.RecordError, r"\.git"):
            self.note("T2")
        self.assertIn("C10.layout", check_codes(self.all_checks()))

    def test_a_clean_repo_has_no_layout_problem(self):
        self.assertEqual(self.all_checks(), [])


class OwnFiles(Base):
    """N7: a Finder file is never a record."""

    def test_ds_store_is_not_committed(self):
        h.git(self.rec.path, "config", "core.excludesFile", os.path.join(self.rec.path, ".git", "x"))
        with open(os.path.join(self.rec.path, ".git", "x"), "w") as f:
            f.write(".DS_Store\n")
        with open(os.path.join(self.rec.task_dir("T1"), ".DS_Store"), "w") as f:
            f.write("x")
        self.note("T2")
        self.assertNotIn(".DS_Store", h.git(self.rec.path, "ls-files").stdout)
        self.assertEqual(self.all_checks(), [])


if __name__ == "__main__":
    unittest.main()
