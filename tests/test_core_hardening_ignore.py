"""HRD, decision M1-26: no ignore rule, and no setting in the records repo's git config or `.git`
folder, may keep a records file out of a commit or change it on the way in. A write commits the
file or stops with an error; `check` names a records file that git ignores."""

import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
import test_core_hardening as t  # noqa: E402
from flowbook import invariants, records  # noqa: E402

LOG = "tasks/T1/events.jsonl"


class Base(t.Base):
    def setUp(self):
        super().setUp()
        home = os.path.join(os.path.dirname(self.root), "userhome")
        os.makedirs(os.path.join(home, "git"), exist_ok=True)
        self.user_config = os.path.join(home, "gitconfig")
        open(self.user_config, "a").close()
        env = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": self.user_config,
                                           "XDG_CONFIG_HOME": home})
        env.start()
        self.addCleanup(env.stop)
        self.xdg_ignore = os.path.join(home, "git", "ignore")

    def write_to(self, path, text, mode="a"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(text)

    def disk_files(self):
        out = []
        for d, dirs, files in os.walk(os.path.join(self.rec.path, "tasks")):
            out += [os.path.relpath(os.path.join(d, f), self.rec.path) for f in files]
        return sorted(out)

    def head_files(self):
        return sorted(h.git(self.rec.path, "ls-tree", "-r", "--name-only", "HEAD",
                            "tasks/").stdout.split())


class IgnoreRules(Base):
    """Every source of ignore rules, with rules that catch a new task and new files of T1."""
    RULES = ("tasks/T9/", "*.md", "evidence/")

    def sources(self, rule):
        g = self.rec.path
        return {
            "records .gitignore": lambda: self.write_to(os.path.join(g, ".gitignore"), rule + "\n"),
            "a .gitignore in tasks/": lambda: self.write_to(os.path.join(g, "tasks", ".gitignore"),
                                                            rule + "\n"),
            ".git/info/exclude": lambda: self.write_to(os.path.join(g, ".git/info/exclude"),
                                                       rule + "\n"),
            "core.excludesFile in the repo config": lambda: (
                self.write_to(os.path.join(g, ".git", "x-ignore"), rule + "\n"),
                h.git(g, "config", "core.excludesFile", os.path.join(g, ".git", "x-ignore"))),
            "core.excludesFile in the user config": lambda: (
                self.write_to(self.xdg_ignore + "2", rule + "\n"),
                h.git(g, "config", "--global", "core.excludesFile", self.xdg_ignore + "2")),
            "the default global gitignore": lambda: self.write_to(self.xdg_ignore, rule + "\n"),
        }

    def test_every_new_records_file_is_committed(self):
        for rule in self.RULES:
            for name in self.sources(rule):
                with self.subTest(source=name, rule=rule):
                    self.setUp()
                    self.sources(rule)[name]()
                    h.new_task(self.m, "T9", self.repos)
                    h.run_stage(self.root, self.cfg, "T1", h.ctx(self.root, self.cfg, h.WORKER),
                                {"a.md": "x"})
                    self.assertIn("tasks/T9/events.jsonl", self.disk_files())
                    self.assertIn("tasks/T1/evidence/understand-1/a.md", self.disk_files())
                    self.assertEqual(self.head_files(), self.disk_files())

    def test_a_torn_new_task_that_git_ignores_is_repaired_first(self):
        self.write_to(os.path.join(self.rec.path, ".git/info/exclude"), "tasks/T9/\n")
        self.put("T9", b'{"actor":{"id"')
        self.write_to(os.path.join(self.rec.task_dir("T9"), "task.md"), "x")   # not only new ones
        self.note("T2")
        self.assertEqual(self.raw("T9"), b"")
        self.assertEqual(self.head_files(), self.disk_files())

    def test_check_names_a_records_file_that_git_ignores(self):
        self.write_to(os.path.join(self.rec.path, ".git/info/exclude"), "*.md\n")
        self.write_to(os.path.join(self.rec.task_dir("T1"), "evidence", "x.md"), "x")
        found = [x for x in self.found(invariants.check_c10) if "C10.ignored" in x]
        self.assertEqual(len(found), 1, found)
        self.assertIn("tasks/T1/evidence/x.md", found[0])
        self.note("T2")
        self.assertEqual(self.found(invariants.check_c10), [])

    def test_its_own_ignore_list_stays_out(self):
        os.makedirs(os.path.join(self.rec.path, "usage"))
        self.write_to(os.path.join(self.rec.path, "usage", "T1.jsonl"), "{}\n")
        self.note("T2")
        tracked = h.git(self.rec.path, "ls-files").stdout.split()
        self.assertFalse([x for x in tracked if x.startswith("usage/") or x == ".lock"], tracked)
        self.assertEqual(self.found(invariants.check_c10), [])

    def test_a_failed_git_add_is_an_error(self):
        real = records.Records._git

        def git(rec, *args, **kw):
            if args[:1] == ("add",):
                return subprocess.CompletedProcess(args, 1, "", "fatal: no")
            return real(rec, *args, **kw)
        with mock.patch.object(records.Records, "_git", git):
            with self.assertRaisesRegex(records.RecordError, "commit was stopped"):
                self.note("T2")


class GitSettings(Base):
    """The same family: settings that make `git add` or `git commit` skip or change files."""

    def config(self, *kv, where="--local"):
        h.git(self.rec.path, "config", where, *kv)

    def hook(self, folder, body, name="pre-commit"):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        self.write_to(path, "#!/bin/sh\n" + body + "\n", "w")
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def committed_whole(self):
        self.note("T1")
        self.note("T2")
        self.assertEqual(self.rec.committed("T1"), self.raw("T1"))
        self.assertEqual(self.head_files(), self.disk_files())

    def test_no_hook_runs(self):
        marker = os.path.join(os.path.dirname(self.root), "hook-ran")
        for name in ("pre-commit", "commit-msg", "post-commit", "post-index-change"):
            self.hook(os.path.join(self.rec.path, ".git", "hooks"), f"touch {marker}", name)
        self.committed_whole()
        self.assertFalse(os.path.exists(marker))

    def test_a_pre_commit_hook_does_not_run(self):
        drop = f"git rm -q --cached {LOG}"
        for how in ("hooks folder", "core.hooksPath"):
            with self.subTest(how=how):
                self.setUp()
                if how == "hooks folder":
                    self.hook(os.path.join(self.rec.path, ".git", "hooks"), drop)
                else:
                    self.hook(os.path.join(self.rec.path, ".git", "myhooks"), drop)
                    self.config("core.hooksPath", os.path.join(self.rec.path, ".git", "myhooks"))
                self.committed_whole()

    def test_sparse_checkout_ignore_stat_and_fsmonitor(self):
        for kv in (("core.sparseCheckout", "true"), ("core.ignoreStat", "true")):
            with self.subTest(setting=kv[0]):
                self.setUp()
                if kv[0] == "core.sparseCheckout":
                    self.write_to(os.path.join(self.rec.path, ".git/info/sparse-checkout"),
                                  "/board.md\n")
                self.config(*kv)
                self.committed_whole()

    def test_a_user_line_end_setting_does_not_stop_writes(self):
        self.config("core.autocrlf", "true", where="--global")
        w = h.ctx(self.root, self.cfg, h.WORKER)
        h.run_stage(self.root, self.cfg, "T1", w, {"a.md": "one\r\ntwo\r\n"})
        self.committed_whole()

    def test_a_filter_that_changes_a_file_stops_the_commit(self):
        self.config("filter.cut.clean", "head -n 1")
        self.write_to(os.path.join(self.rec.path, ".git/info/attributes"), "*.jsonl filter=cut\n")
        head = h.git(self.rec.path, "rev-parse", "HEAD").stdout
        with self.assertRaisesRegex(records.RecordError, "commit was stopped.*events.jsonl"):
            self.note("T1")
        self.assertEqual(h.git(self.rec.path, "rev-parse", "HEAD").stdout, head)

    def test_a_filter_that_changes_any_other_file_stops_the_commit(self):
        self.config("filter.cut.clean", "head -n 1")
        self.write_to(os.path.join(self.rec.path, ".git/info/attributes"), "a.md filter=cut\n")
        w = h.ctx(self.root, self.cfg, h.WORKER)
        with self.assertRaisesRegex(records.RecordError, "commit was stopped.*a.md"):
            h.run_stage(self.root, self.cfg, "T1", w, {"a.md": "one\ntwo\n"})

    def test_a_replaced_object_does_not_fake_the_history(self):
        full = self.raw("T1")
        cut = full.split(b"\n")[0] + b"\n"
        new = subprocess.run(["git", "-C", self.rec.path, "hash-object", "-w", "--stdin"],
                             input=cut, capture_output=True, check=True).stdout.decode().strip()
        old = h.git(self.rec.path, "rev-parse", f"HEAD:{LOG}").stdout.strip()
        h.git(self.rec.path, "replace", old, new)
        self.put("T1", cut, "wb")
        with self.assertRaises(records.RecordError):
            self.note("T1")
        self.assertTrue(self.found(invariants.check_c2))


if __name__ == "__main__":
    unittest.main()
