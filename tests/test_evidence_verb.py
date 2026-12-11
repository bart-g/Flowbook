"""T08 through the CLI: the `record evidence` verb, stale checks at close, the shipped-content rule.

Gate answers go through the library with a human actor on the `tty` channel, because the
`human` verb is T07's. Every other step uses the real CLI parser (`cli.build_parser`, with verb
discovery) against a temporary project.
"""

import contextlib
import copy
import hashlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import cli, ops, project, stamp  # noqa: E402

WORKER = "worker:fb-w1"
MANAGER = "manager:mgr"


class CliBase(unittest.TestCase):
    config = None

    def setUp(self):
        self.p = h.TempProject(self.config)
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        patcher = mock.patch.object(project, "load_project",
                                    lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def run_cli(self, actor, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"FLOWBOOK_ACTOR": actor}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:          # argparse usage errors
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, actor, *argv):
        code, out, err = self.run_cli(actor, *argv)
        self.assertEqual(code, 0, f"{argv}: {err}")
        return out

    def events(self):
        return h.read_events(self.root, "T1", self.cfg)

    def st(self):
        return ops.load(self.m, "T1")

    def new(self, level="L1"):
        r = self.repos[0]
        repo = ",".join(f"{k}={r[k]}" for k in ("id", "path", "worktree", "branch", "target",
                                                 "base"))
        self.ok(MANAGER, "task", "new", "T1", "--title", "Example", "--flow", "task",
                "--goal", "g", "--criteria", "c1", "--output", "code", "--level", level,
                "--level-reason", "r", "--repo", repo, "--worker", "fb-w1")

    def stage(self, files=None, checks=None, edit=None):
        """One stage through the CLI: start, edit, record each check, write files, done."""
        self.ok(WORKER, "stage", "start", "T1")
        run = self.st()["running"]
        if edit:
            h.edit(self.root, edit)
        d = h.staging_dir(self.root, self.cfg, "T1", run["stage"], run["attempt"])
        for name, result in (checks or {}).items():
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{name}.log"), "w") as f:
                f.write(f"{name}: {result}\n")
            self.ok(WORKER, "record", "evidence", "T1", f"{name}.log", "--check", name,
                    "--result", result)
        h.write_stage_files(self.root, self.cfg, "T1", run["stage"], run["attempt"], files)
        self.ok(WORKER, "stage", "done", "T1")

    def to_end(self):
        """L1 task: every stage through the CLI, the ship gate answered yes."""
        self.new()
        self.stage()
        self.stage({"PLAN.md": "p"})
        self.stage(edit="# S1")
        self.stage({"review-findings.md": "r"})
        self.stage(checks={"tests": "pass"})
        self.stage({"change.md": "c"})
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "ship", "answer": "yes", "comment": "", "stamp": {}})
        s = self.st()
        self.assertEqual((s["state"], s["cursor_stage"]), ("ready", None))


class RecordVerb(CliBase):
    def test_record_verb_discovers_the_evidence_kind(self):
        from flowbook.verbs import record
        self.assertIn("evidence", record.discover_kinds())
        args = cli.build_parser().parse_args(["record", "evidence", "T1", "x.log"])
        self.assertTrue(callable(args.func))

    def start_with_log(self, text="tests: pass\n"):
        self.new()
        self.ok(WORKER, "stage", "start", "T1")
        d = h.staging_dir(self.root, self.cfg, "T1", "understand", 1)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "t.log"), "w") as f:
            f.write(text)
        return d

    def test_record_evidence_hashes_copies_and_stamps(self):
        self.start_with_log()
        h.edit(self.root, "# dirty")      # the stamp is the worktree content, not HEAD
        out = self.ok(WORKER, "record", "evidence", "T1", "t.log", "--check", "tests",
                      "--result", "pass")
        ev = self.events()[-1]
        self.assertEqual(ev["type"], "evidence.added")
        d = ev["data"]
        self.assertEqual(d["sha256"], hashlib.sha256(b"tests: pass\n").hexdigest())
        self.assertEqual(d["bytes"], len(b"tests: pass\n"))
        self.assertEqual(d["stamp"], stamp.compute(self.repos))
        self.assertEqual((d["kind"], d["check"], d["result"]), ("check", "tests", "pass"))
        self.assertEqual(d["path"], "evidence/understand-1/t.log")
        copied = os.path.join(self.root, ".flowbook/records/tasks/T1", d["path"])
        with open(copied, "rb") as f:
            self.assertEqual(f.read(), b"tests: pass\n")
        self.assertIn("evidence/understand-1/t.log", out)
        self.assertIn(stamp.short(d["stamp"]), out)

    def test_kind_defaults_to_log_without_a_check(self):
        self.start_with_log()
        self.ok(WORKER, "record", "evidence", "T1", "t.log")
        d = self.events()[-1]["data"]
        self.assertEqual(d["kind"], "log")
        self.assertNotIn("check", d)

    def test_no_option_takes_a_hash_or_a_stamp(self):
        self.start_with_log()
        n = len(self.events())
        for extra in (["--sha256", "0" * 64], ["--stamp", "home=" + "0" * 40], ["--bytes", "1"]):
            code, _, _ = self.run_cli(WORKER, "record", "evidence", "T1", "t.log", *extra)
            self.assertEqual(code, 2, extra)
        self.assertEqual(len(self.events()), n)

    def test_bad_result_and_result_without_check_refused(self):
        self.start_with_log()
        n = len(self.events())
        code, _, _ = self.run_cli(WORKER, "record", "evidence", "T1", "t.log", "--check", "tests",
                                  "--result", "maybe")
        self.assertEqual(code, 2)
        code, _, err = self.run_cli(WORKER, "record", "evidence", "T1", "t.log",
                                    "--result", "pass")
        self.assertEqual(code, 2)
        self.assertIn("refused", err)
        code, _, err = self.run_cli(WORKER, "record", "evidence", "T1", "t.log",
                                    "--check", "tests")
        self.assertEqual(code, 2)
        self.assertEqual(len(self.events()), n)

    def test_refused_when_no_attempt_runs(self):
        self.new()
        code, _, err = self.run_cli(WORKER, "record", "evidence", "T1", "t.log")
        self.assertEqual(code, 2)
        self.assertIn("running", err)

    def test_path_outside_staging_refused(self):
        self.start_with_log()
        for bad in ("../x.log", "/etc/hosts"):
            code, _, err = self.run_cli(WORKER, "record", "evidence", "T1", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("refused", err)


class CloseRefusal(CliBase):
    """Done when, clause 1: a file change after a pass makes close fail with a named stale check."""

    def test_close_after_fresh_pass_succeeds(self):
        self.to_end()
        self.ok(MANAGER, "task", "close", "T1", "--reason", "done")
        self.assertEqual(self.st()["state"], "closed")

    def test_file_change_after_pass_makes_close_fail_naming_the_check(self):
        self.to_end()
        h.edit(self.root, "# after the pass")
        n = len(self.events())
        code, _, err = self.run_cli(MANAGER, "task", "close", "T1", "--reason", "done")
        self.assertEqual(code, 2)
        self.assertIn("tests: stale", err)
        code, _, err = self.run_cli(MANAGER, "task", "ship", "T1")
        self.assertEqual(code, 2)
        self.assertIn("tests: stale", err)
        self.assertEqual(len(self.events()), n)
        self.assertEqual(self.st()["state"], "ready")

    def test_new_untracked_file_also_makes_the_check_stale(self):
        self.to_end()
        with open(os.path.join(self.root, "new_file.txt"), "w") as f:
            f.write("x\n")
        code, _, err = self.run_cli(MANAGER, "task", "close", "T1", "--reason", "done")
        self.assertEqual(code, 2)
        self.assertIn("tests: stale", err)


class CloseRefusalNoRebind(CloseRefusal):
    """The same with `rebind: false` on the ship gate: the stale check alone refuses close."""
    config = copy.deepcopy(h.EXAMPLE_CONFIG)
    config["flows"]["task"]["gates"]["ship"]["rebind"] = False

    def test_only_the_stale_check_is_named(self):
        self.to_end()
        h.edit(self.root, "# after the pass")
        code, _, err = self.run_cli(MANAGER, "task", "close", "T1", "--reason", "done")
        self.assertEqual(code, 2)
        self.assertIn("required checks: tests: stale", err)
        self.assertNotIn("final stamp", err)


class ShippedContent(CliBase):
    """Done when, clause 2: after a ship, a changed worktree blocks close."""

    def test_changed_worktree_after_ship_blocks_close(self):
        self.to_end()
        self.ok(MANAGER, "task", "ship", "T1", "--link", "change_request=cr-1")
        self.assertEqual(self.st()["state"], "shipped")
        app = os.path.join(self.root, "app.py")
        with open(app) as f:
            before = f.read()
        h.edit(self.root, "# after ship")
        n = len(self.events())
        code, _, err = self.run_cli(MANAGER, "task", "close", "T1", "--reason", "landed")
        self.assertEqual(code, 2)
        self.assertIn("changed since ship", err)
        self.assertEqual(len(self.events()), n)
        self.assertEqual(self.st()["state"], "shipped")
        with open(app, "w") as f:           # the rule is about content: undo the change
            f.write(before)
        self.ok(MANAGER, "task", "close", "T1", "--reason", "landed")
        self.assertEqual(self.st()["state"], "closed")

    def test_unchanged_worktree_after_ship_closes(self):
        self.to_end()
        self.ok(MANAGER, "task", "ship", "T1")
        self.ok(MANAGER, "task", "close", "T1", "--reason", "landed")
        s = self.st()
        self.assertEqual((s["state"], s["resolution"]), ("closed", "done"))


if __name__ == "__main__":
    unittest.main()
