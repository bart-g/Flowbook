"""T10: the invariants that waited for T06 and T10: C2, C3, C5, C12 (spec §10, §9.3)."""

import io
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import cli, config, events as E, invariants, ops  # noqa: E402
from t05_fixtures import GitFixtureCase, git  # noqa: E402


def codes(problems):
    return [p.code for p in problems]


class Base(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.addCleanup(self.p.__exit__, None, None, None)
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.mgr = h.ctx(self.root, self.cfg, h.MANAGER)
        self.rec = self.mgr.records
        h.new_task(self.mgr, "T1", self.repos)
        h.new_task(self.mgr, "T2", self.repos)

    def path(self, *parts):
        return os.path.join(self.rec.path, *parts)

    def rewrite(self, rel, old, new):
        with open(self.path(rel), "rb") as f:
            raw = f.read()
        self.assertIn(old, raw)
        with open(self.path(rel), "wb") as f:
            f.write(raw.replace(old, new, 1))


class Table(unittest.TestCase):
    def test_c2_c3_c5_c12_have_runners(self):
        for cid in ("C2", "C3", "C5", "C12"):
            self.assertIsNotNone(invariants.CHECKS[cid].run, cid)

    def test_c6_still_waits_with_a_reason(self):
        # T07 built C4 (T07 AC5); C6 still waits for T08.
        self.assertIsNotNone(invariants.CHECKS["C4"].run)
        self.assertIsNone(invariants.CHECKS["C6"].run)
        self.assertIn("T08", invariants.CHECKS["C6"].waits_for)


class C5Render(Base):
    """AC3: the board and task.md are never edited by hand; check re-renders and compares."""

    def c5(self):
        return invariants.check_c5(self.root, self.cfg)

    def test_clean_records_pass(self):
        self.assertEqual([], [str(p) for p in self.c5()])

    def test_board_edited_by_hand(self):
        self.rewrite("board.md", b"| T1 |", b"| T1 edited |")
        problems = self.c5()
        self.assertEqual(["C5.board"], codes(problems))
        self.assertEqual("error", problems[0].severity)

    def test_board_deleted(self):
        os.remove(self.path("board.md"))
        self.assertEqual(["C5.board"], codes(self.c5()))

    def test_task_md_edited_by_hand(self):
        self.rewrite("tasks/T2/task.md", b"Do the thing", b"Do another thing")
        problems = self.c5()
        self.assertEqual(["C5.task_md"], codes(problems))
        self.assertIn("T2", problems[0].where)

    def test_task_md_deleted(self):
        os.remove(self.path("tasks", "T1", "task.md"))
        self.assertEqual(["C5.task_md"], codes(self.c5()))

    def test_no_tasks_and_no_board_is_clean(self):
        with h.TempProject() as p:
            self.assertEqual([], invariants.check_c5(p.root, p.cfg))


class C2History(Base):
    def test_clean_records_pass(self):
        self.assertEqual([], invariants.check_c2(self.root, self.cfg))

    def test_removed_tail_is_found(self):
        with open(self.path("tasks", "T1", "events.jsonl"), "rb") as f:
            lines = f.read().splitlines(keepends=True)
        with open(self.path("tasks", "T1", "events.jsonl"), "wb") as f:
            f.write(b"".join(lines[:-1]))
        problems = invariants.check_c2(self.root, self.cfg)
        self.assertEqual(["C2.history"], codes(problems))
        self.assertIn("T1", problems[0].where)

    def test_tail_removed_and_recommitted_is_still_found(self):
        """T06 review S1: a check against HEAD alone misses this; history does not."""
        with open(self.path("tasks", "T1", "events.jsonl"), "rb") as f:
            lines = f.read().splitlines(keepends=True)
        with open(self.path("tasks", "T1", "events.jsonl"), "wb") as f:
            f.write(b"".join(lines[:-1]))
        h.git(self.rec.path, "add", "-A")
        h.git(self.rec.path, "commit", "-q", "-m", "hide it")
        self.assertIn("C2.history", codes(invariants.check_c2(self.root, self.cfg)))


class C3Fold(Base):
    def test_clean_records_pass(self):
        self.assertEqual([], invariants.check_c3(self.root, self.cfg))

    def test_illegal_transition_is_found(self):
        evs = h.read_events(self.root, "T1")
        body = {"v": E.VERSION, "seq": len(evs) + 1, "ts": "2026-12-08T00:00:00Z", "task": "T1",
                "type": "task.shipped", "actor": dict(h.MANAGER), "channel": "agent",
                "data": {"stamp": None, "links": []}}
        with open(self.path("tasks", "T1", "events.jsonl"), "ab") as f:
            f.write(E.line(E.seal(body, evs[-1]["hash"])))
        problems = invariants.check_c3(self.root, self.cfg)
        self.assertEqual(["C3.illegal"], codes(problems))
        self.assertIn("seq 3", problems[0].message)

    def test_broken_chain_is_left_to_c1(self):
        self.rewrite("tasks/T1/events.jsonl", b'"Example"', b'"Edited!"')
        self.assertEqual([], invariants.check_c3(self.root, self.cfg))


class C12Base(Base):
    def test_clean_records_pass(self):
        self.assertEqual([], invariants.check_c12(self.root, self.cfg))

    def test_base_no_longer_on_target(self):
        h.edit(self.root, "more")
        h.git(self.root, "commit", "-q", "-am", "second")
        new_base = h.git(self.root, "rev-parse", "HEAD").stdout.strip()
        repos = [dict(self.repos[0], base=new_base)]
        h.new_task(self.mgr, "T3", repos)
        self.assertEqual([], invariants.check_c12(self.root, self.cfg))
        h.git(self.root, "reset", "-q", "--hard", "HEAD~1")
        problems = invariants.check_c12(self.root, self.cfg)
        self.assertEqual(["C12.base"], codes(problems))
        self.assertIn("T3", problems[0].where)

    def test_missing_repo_is_a_warning(self):
        other = os.path.join(os.path.dirname(self.root), "other")
        h.git(os.path.dirname(self.root), "clone", "-q", self.root, other)
        second = dict(self.repos[0], id="other", path=other, worktree=other)
        h.new_task(self.mgr, "T3", [self.repos[0], second])
        shutil.rmtree(other)
        problems = [p for p in invariants.check_c12(self.root, self.cfg) if "T3" in p.where]
        self.assertEqual(["C12.repo_missing"], codes(problems))
        self.assertEqual("warning", problems[0].severity)


class CheckVerb(GitFixtureCase):
    """`flowbook check` on a real project with a task in it."""

    def setUp(self):
        super().setUp()
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "init")
        base = subprocess.run(["git", "-C", str(self.project), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        branch = subprocess.run(["git", "-C", str(self.project), "rev-parse", "--abbrev-ref",
                                 "HEAD"], capture_output=True, text=True).stdout.strip()
        cfg = config.load_config(self.project)
        c = ops.Context(root=str(self.project), config=cfg, actor=h.MANAGER)
        ops.task_new(c, "T1", title="Fixture task", flow="review", goal="g", criteria=["c"],
                     output="o", repos=[{"id": "home", "path": str(self.project),
                                         "worktree": str(self.project), "branch": branch,
                                         "target": branch, "base": base}],
                     level={"proposed": "L2", "chosen": "L2", "reason": "r"})

    def run_check(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["check", "--dir", str(self.project)])
        return code, out.getvalue()

    def test_clean_project_passes_and_only_c6_skips(self):
        code, out = self.run_check()
        self.assertEqual(0, code, out)
        skips = sorted(x.split()[1].rstrip(":") for x in out.splitlines() if x.startswith("SKIP"))
        self.assertEqual(["C6"], skips)   # C4 is built by T07 (T07 AC5)

    def test_hand_edited_board_fails_check(self):
        board = self.records / "board.md"
        board.write_text(board.read_text() + "hand edit\n")
        code, out = self.run_check()
        self.assertEqual(1, code, out)
        self.assertIn("ERROR C5.board", out)


if __name__ == "__main__":
    unittest.main()
