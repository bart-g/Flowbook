"""T10: the `render` verb and its kinds (layout contract; spec §11.2)."""

import argparse
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import board, cli, ops, project, taskmd  # noqa: E402
from flowbook.verbs import render as render_verb  # noqa: E402


def parser():
    p = argparse.ArgumentParser(prog="flowbook")
    sub = p.add_subparsers(dest="verb", required=True)
    render_verb.register(sub)
    return p


class Discovery(unittest.TestCase):
    def test_render_is_a_discovered_verb(self):
        self.assertIn("render", cli.discover_verbs())

    def test_kinds_are_discovered_from_render_kinds(self):
        kinds = render_verb.discover_kinds()
        self.assertIn("board", kinds)
        self.assertIn("task", kinds)
        self.assertEqual(sorted(kinds), kinds)

    def test_help_lists_the_kinds(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            parser().parse_args(["render", "--help"])
        self.assertIn("board", out.getvalue())
        self.assertIn("task", out.getvalue())


class Verb(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.addCleanup(self.p.__exit__, None, None, None)
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        patcher = mock.patch.object(project, "load_project",
                                    lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mgr = h.ctx(self.root, self.cfg, h.MANAGER)
        self.rec = self.mgr.records
        h.new_task(self.mgr, "T1", self.repos)
        h.new_task(self.mgr, "T2", self.repos)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("FLOWBOOK_ACTOR", None)     # rendering needs no actor
            args = parser().parse_args(list(argv))
            code = args.func(args)
        return code, out.getvalue(), err.getvalue()

    def read(self, *parts):
        with open(os.path.join(self.rec.path, *parts), "rb") as f:
            return f.read()

    def test_render_board_rewrites_a_deleted_board(self):
        before = self.read("board.md")
        os.remove(os.path.join(self.rec.path, "board.md"))
        code, out, err = self.run_cli("render", "board")
        self.assertEqual(0, code, err)
        self.assertEqual(before, self.read("board.md"))

    def test_render_board_twice_is_identical(self):
        self.run_cli("render", "board")
        first = self.read("board.md")
        self.run_cli("render", "board")
        self.assertEqual(first, self.read("board.md"))

    def test_render_board_stdout_writes_nothing(self):
        os.remove(os.path.join(self.rec.path, "board.md"))
        code, out, err = self.run_cli("render", "board", "--stdout")
        self.assertEqual(0, code, err)
        self.assertEqual(board.render_records(self.rec), out)
        self.assertFalse(os.path.exists(os.path.join(self.rec.path, "board.md")))

    def test_render_task_reuses_taskmd(self):
        before = self.read("tasks", "T1", "task.md")
        os.remove(os.path.join(self.rec.path, "tasks", "T1", "task.md"))
        code, out, err = self.run_cli("render", "task", "T1")
        self.assertEqual(0, code, err)
        self.assertEqual(before, self.read("tasks", "T1", "task.md"))
        st = ops.load(self.mgr, "T1")
        self.assertEqual(taskmd.render(st, self.rec.load_snapshot(st["config_version"])),
                         self.read("tasks", "T1", "task.md").decode("utf-8"))

    def test_render_task_unknown_is_refused(self):
        code, out, err = self.run_cli("render", "task", "T99")
        self.assertEqual(2, code)
        self.assertIn("does not exist", err)

    def test_render_writes_no_event(self):
        before = [self.read("tasks", t, "events.jsonl") for t in ("T1", "T2")]
        self.run_cli("render", "board")
        self.run_cli("render", "task", "T1")
        self.run_cli("render", "task", "T2", "--stdout")
        self.assertEqual(before, [self.read("tasks", t, "events.jsonl") for t in ("T1", "T2")])


if __name__ == "__main__":
    unittest.main()
