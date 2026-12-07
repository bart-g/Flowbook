"""AC2: the T06 verbs `task` and `stage` register and drive the operations."""

import argparse
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops, project  # noqa: E402
from flowbook.verbs import stage as stage_verb  # noqa: E402
from flowbook.verbs import task as task_verb  # noqa: E402


def parser():
    p = argparse.ArgumentParser(prog="flowbook")
    sub = p.add_subparsers(dest="verb", required=True)
    task_verb.register(sub)
    stage_verb.register(sub)
    return p


class Verbs(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        patcher = mock.patch.object(project, "load_project",
                                    lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def run_cli(self, actor, *argv):
        env = {"FLOWBOOK_ACTOR": actor} if actor else {}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if not actor:
                os.environ.pop("FLOWBOOK_ACTOR", None)
            args = parser().parse_args(list(argv))
            code = args.func(args)
        return code, out.getvalue(), err.getvalue()

    def new(self):
        r = self.repos[0]
        repo = ",".join(f"{k}={r[k]}" for k in ("id", "path", "worktree", "branch", "target",
                                                 "base"))
        return self.run_cli("manager:mgr", "task", "new", "T1", "--title", "Example",
                            "--flow", "task", "--goal", "g", "--criteria", "c1",
                            "--criteria", "c2", "--output", "code", "--level", "L2",
                            "--level-reason", "r", "--repo", repo, "--worker", "fb-w1",
                            "--link", "ticket=TCK-1")

    def test_task_new_status_show(self):
        code, _, err = self.new()
        self.assertEqual(code, 0, err)
        code, out, _ = self.run_cli("manager:mgr", "task", "status", "T1", "--json")
        st = json.loads(out)
        self.assertEqual((st["state"], st["cursor"], st["pending_gates"]),
                         ("ready", "understand", []))
        code, out, _ = self.run_cli("worker:fb-w1", "task", "show", "T1")
        self.assertIn("| State | ready |", out)

    def test_stage_start_done_abort(self):
        self.new()
        code, out, err = self.run_cli("worker:fb-w1", "stage", "start", "T1")
        self.assertEqual(code, 0, err)
        self.assertIn("understand", out)
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        code, _, err = self.run_cli("worker:fb-w1", "stage", "done", "T1")
        self.assertEqual(code, 0, err)
        self.run_cli("worker:fb-w1", "stage", "start", "T1")
        code, _, err = self.run_cli("manager:mgr", "stage", "abort", "T1", "--reason",
                                    "worker_lost")
        self.assertEqual(code, 0, err)
        self.assertEqual(ops.load(h.ctx(self.root, self.cfg, h.MANAGER), "T1")["state"], "ready")

    def test_refusal_exit_code_and_reason(self):
        self.new()
        code, _, err = self.run_cli("worker:fb-w1", "stage", "done", "T1")
        self.assertEqual(code, 2)
        self.assertIn("refused", err)

    def test_contract_failure_exit_code(self):
        self.new()
        self.run_cli("worker:fb-w1", "stage", "start", "T1")
        code, _, err = self.run_cli("worker:fb-w1", "stage", "done", "T1")
        self.assertEqual(code, 3)
        self.assertIn("handoff", err)

    def test_actor_required(self):
        self.new()
        code, _, err = self.run_cli(None, "task", "cancel", "T1", "--reason", "x")
        self.assertNotEqual(code, 0)
        self.assertIn("FLOWBOOK_ACTOR", err)

    def test_block_unblock_cancel(self):
        self.new()
        self.run_cli("worker:fb-w1", "stage", "start", "T1")
        code, _, err = self.run_cli("worker:fb-w1", "stage", "block", "T1", "--reason", "r")
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli("worker:fb-w1", "stage", "unblock", "T1")
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli("worker:fb-w1", "task", "cancel", "T1", "--reason", "stuck")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
