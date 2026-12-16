"""CRF (Bart's decisions M1-18, M1-19): a crash in one task never harms it through a write to
another task, and `flowbook check` says when the next write repairs what it reports."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
import test_record_kill as k  # noqa: E402
from flowbook import events, invariants, ops, records  # noqa: E402
from flowbook.render_kinds import board as render_board  # noqa: E402
from flowbook.render_kinds import task as render_task  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = """version = 1
[records]
path = ".flowbook/records"
staging = ".flowbook/staging"
[flows.task]
gates = {{ plan = "after plan" }}
[[flows.task.stages]]
id = "plan"
skill = "{skill}"
read_only = true
outputs = [{{ path = "PLAN.md", required = true }}]
[[flows.task.stages]]
id = "test"
skill = "{skill}"
read_only = true
checks = ["tests"]
"""
# The shipped CLI has no switch for a fault point, so the child sets it in code, then runs main.
FAULTED = ("import sys; from flowbook import records; from flowbook.cli import main; "
           "records.FAULT = (sys.argv[1], sys.argv[2]); sys.exit(main(sys.argv[3:]))")


class RealCli(unittest.TestCase):
    """The manager's reproduction: every command is a real `flowbook` process."""

    def setUp(self):
        p = h.TempProject()
        p.__enter__()
        self.addCleanup(p.__exit__, None, None, None)
        self.root, self.repos = p.root, p.repos
        fb = os.path.join(self.root, ".flowbook")
        os.makedirs(fb)
        skill = os.path.join(fb, "SKILL.md")
        with open(skill, "w") as f:
            f.write("skill\n")
        with open(os.path.join(fb, "config.toml"), "w") as f:
            f.write(CONFIG.format(skill=skill))
        self.rec = os.path.join(fb, "records")
        for t in ("T1", "T2"):
            self.ok("manager:mgr", "task", "new", t, "--title", "Demo", "--flow", "task",
                    "--goal", "g", "--criteria", "c", "--output", "code", "--worker", "w1",
                    "--repo", ",".join(f"{x}={y}" for x, y in self.repos[0].items()))
        self.ok("worker:w1", "stage", "start", "T1")
        h.write_stage_files(self.root, {}, "T1", "plan", 1, {"PLAN.md": "plan"})

    def env(self, actor):
        env = dict(os.environ, **h.GIT_ENV, PYTHONPATH=REPO, PYTHONDONTWRITEBYTECODE="1",
                   FLOWBOOK_ACTOR=actor)
        env.pop("FLOWBOOK_AGENT", None)
        return env

    def cli(self, actor, *argv):
        return subprocess.run([sys.executable, "-m", "flowbook", *argv], cwd=self.root,
                              env=self.env(actor), capture_output=True, text=True)

    def ok(self, actor, *argv):
        r = self.cli(actor, *argv)
        self.assertEqual(r.returncode, 0, f"{argv}: {r.stdout}{r.stderr}")
        return r.stdout

    def killed(self, point, actor, *argv):
        mark = os.path.join(os.path.dirname(self.root), f"mark-{point}")
        proc = subprocess.Popen([sys.executable, "-c", FAULTED, point, mark, *argv],
                                cwd=self.root, env=self.env(actor), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        k.kill_at(self, proc, mark, point)

    def check(self):
        r = self.cli("manager:mgr", "check")
        return r.returncode, [x for x in r.stdout.splitlines() if x.startswith("ERROR")], r.stderr

    def test_torn_write_then_other_task_then_first_task_again(self):
        before = h.read_events(self.root, "T1")
        self.killed("torn", "worker:w1", "stage", "done", "T1")
        self.ok("worker:w1", "stage", "start", "T2")
        head = h.git(self.rec, "show", "HEAD:tasks/T1/events.jsonl").stdout
        self.assertTrue(head.endswith("\n"), "a half line is in the records git history")
        self.ok("worker:w1", "task", "status", "T1")
        self.ok("worker:w1", "stage", "done", "T1")
        self.ok("manager:mgr", "task", "cancel", "T1", "--reason", "probe")
        evs = h.read_events(self.root, "T1")
        self.assertEqual(evs[:len(before)], before)
        self.assertEqual(evs[len(before)]["type"], "record.repaired")
        self.assertTrue(k.batches_complete(evs))
        self.assertEqual(self.check(), (0, [], ""))

    def test_check_says_a_torn_tail_is_repairable(self):
        self.killed("torn", "worker:w1", "stage", "done", "T1")
        code, errors, _ = self.check()
        self.assertEqual((code, len(errors)), (1, 1), errors)
        self.assertIn("C1.chain T1", errors[0])
        self.assertIn("repairable: the next write to any task fixes it", errors[0])
        self.ok("worker:w1", "stage", "start", "T2")
        self.assertEqual(self.check(), (0, [], ""))

    def test_check_says_stale_renders_are_repairable(self):
        # Each write changes the state or the section of T1, so the board always differs.
        for point, *argv in (
                ("appended", "manager:mgr", "task", "cancel", "T1", "--reason", "x"),
                ("rendered", "worker:w1", "stage", "done", "T1")):
            with self.subTest(point=point):
                self.killed(point, *argv)
                code, errors, _ = self.check()
                self.assertEqual(code, 1)
                self.assertEqual([e.split()[1] for e in errors], ["C5.task_md", "C5.board"])
                for e in errors:
                    self.assertIn("repairable: the next write to any task fixes it", e)
                self.ok("manager:mgr", "task", "cancel", "T2", "--reason", "x")
                self.assertEqual(self.check(), (0, [], ""))

    def test_a_damaged_other_task_is_named_on_stderr(self):
        path = os.path.join(self.rec, "tasks/T1/events.jsonl")
        with open(path, "rb") as f:
            good = f.read()
        with open(path, "wb") as f:
            f.write(good.replace(b'"seq":2', b'"seq":7', 1))
        for argv in (("task", "cancel", "T2", "--reason", "x"), ("render", "board")):
            with self.subTest(argv=argv):           # on every write, not only the first
                r = self.cli("manager:mgr", *argv)
                self.assertEqual(r.returncode, 0, r.stderr)
                lines = r.stderr.splitlines()
                self.assertEqual(len(lines), 1, lines)
                self.assertIn("warning: task T1 is damaged and was left out of the commit: "
                              "hash chain broken at seq 2", lines[0])
                self.assertIn("flowbook check", lines[0])
        with open(path, "wb") as f:
            f.write(good)
        r = self.cli("manager:mgr", "task", "cancel", "T2", "--reason", "y")
        self.assertEqual((r.returncode, r.stderr), (0, ""))


class Base(unittest.TestCase):
    def setUp(self):
        p = h.TempProject()
        p.__enter__()
        self.addCleanup(p.__exit__, None, None, None)
        self.root, self.cfg, self.repos = p.root, p.cfg, p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.rec = self.m.records
        for t in ("T1", "T2", "T3"):
            h.new_task(self.m, t, self.repos)

    def note(self, task, text="x"):
        return ops.append(self.m, task, "note.added", {"kind": "note", "text": text})

    def raw(self, task):
        with open(self.rec.events_path(task), "rb") as f:
            return f.read()

    def put(self, task, data, mode="ab"):
        os.makedirs(self.rec.task_dir(task), exist_ok=True)
        with open(self.rec.events_path(task), mode) as f:
            f.write(data)

    def types(self, task):
        return [e["type"] for e in h.read_events(self.root, task)]

    def batch(self, task, texts):
        """The bytes of a batch of notes that would follow the task's last event."""
        evs = h.read_events(self.root, task)
        return b"".join(events.line(e) for e in ops._seal_batch(
            task, evs, [{"type": "note.added", "actor": h.MANAGER, "channel": "agent",
                         "data": {"kind": "note", "text": t}} for t in texts],
            "2026-12-15T10:00:00Z"))

    def problems(self):
        return [str(p) for c in (invariants.check_c1, invariants.check_c2, invariants.check_c3,
                                 invariants.check_c5, invariants.check_c10, invariants.check_c11)
                for p in c(self.root, self.cfg)]


class RepairOthers(Base):
    def test_every_cut_of_a_batch_is_dropped_whole(self):
        # Cuts in a line, in a multi-byte character, at a line end, and just before the last one.
        for name in ("start", "character", "line end", "second line", "last newline"):
            with self.subTest(cut=name):
                good, data = self.raw("T1"), self.batch("T1", ["zrób", "two", "three"])
                one = data.index(b"\n") + 1
                cut = {"start": 1, "character": data.index("ó".encode()) + 1, "line end": one,
                       "second line": one + 30, "last newline": len(data) - 1}[name]
                self.put("T1", data[:cut])
                self.note("T2")
                self.assertTrue(self.raw("T1").startswith(good))
                added = [json.loads(x) for x in self.raw("T1")[len(good):].splitlines()]
                self.assertEqual([e["type"] for e in added], ["record.repaired"])
                self.assertEqual(added[0]["data"]["truncated_bytes"], cut)
                self.assertEqual(self.problems(), [])

    def test_a_whole_batch_that_was_not_committed_is_kept(self):
        data = self.batch("T1", ["one", "two"])
        self.put("T1", data)
        self.note("T2")
        self.assertTrue(self.raw("T1").endswith(data))
        self.assertEqual(self.problems(), [])

    def test_two_tasks_torn_at_once(self):
        self.put("T1", b'{"actor":{"id"')
        self.put("T3", self.batch("T3", ["one", "two"])[:-20])
        self.note("T2")
        self.assertEqual(self.types("T1")[-1], "record.repaired")
        self.assertEqual(self.types("T3")[-1], "record.repaired")
        self.assertEqual(self.problems(), [])

    def test_the_written_task_is_torn_too(self):
        self.put("T1", b'{"actor":{"id"')
        self.put("T2", b'{"actor":{"id"')
        self.note("T2")
        for rev in ("HEAD", "HEAD~1"):              # no commit on the way holds a half line
            head = self.rec.committed("T1", rev)
            self.assertTrue(head.endswith(b"\n"), rev)
            evs, keep = self.rec.parse(head)
            self.assertEqual(keep, len(head))
            self.rec.verify("T1", evs)
        self.assertEqual(self.types("T1")[-1], "record.repaired")
        self.assertEqual(self.types("T2")[-2:], ["record.repaired", "note.added"])
        subjects = h.git(self.rec.path, "log", "-2", "--format=%s").stdout.splitlines()
        self.assertEqual(subjects[0], "T2: note.added")
        self.assertIn("T1: record.repaired", subjects[1])
        self.assertIn("T2: record.repaired", subjects[1])
        self.note("T1")
        self.assertEqual(self.problems(), [])

    def test_task_untouched_for_a_long_time(self):
        for i in range(5):
            self.note("T2", str(i))
        self.put("T1", b'{"actor":{"id"')
        for name in ("events.jsonl", "task.md"):
            os.utime(os.path.join(self.rec.task_dir("T1"), name), (1577836800, 1577836800))
        self.note("T2")
        self.assertEqual(self.types("T1")[-1], "record.repaired")
        self.assertEqual(self.problems(), [])

    def test_killed_first_write_of_a_new_task(self):
        # A user setting that hides untracked files from `git status` must not hide the task.
        h.git(self.rec.path, "config", "status.showUntrackedFiles", "no")
        self.put("T9", b'{"actor":{"id"')
        self.note("T2")
        self.assertEqual(self.raw("T9"), b"")       # no event was ever complete: nothing to chain to
        self.assertEqual(self.problems(), [])
        h.new_task(self.m, "T9", self.repos)
        self.assertEqual(self.types("T9"), ["task.created", "task.assigned"])

    def test_refused_write_still_repairs(self):
        self.put("T1", b'{"actor":{"id"')
        with self.assertRaises(ops.Refused):
            ops.task_ship(self.m, "T2")
        self.assertEqual(self.types("T1")[-1], "record.repaired")
        self.assertEqual(self.problems(), [])

    def test_render_commits_no_half_line(self):
        a = mock.Mock(stdout=False, id="T2")
        for fn in (render_board._board, render_task._task):
            with self.subTest(fn=fn.__module__), mock.patch("builtins.print"):
                self.put("T1", b'{"actor":{"id"')
                fn(self.m, a)
                self.assertEqual(self.types("T1")[-1], "record.repaired")
                self.assertEqual(self.rec.committed("T1"), self.raw("T1"))
                self.assertEqual(self.problems(), [])

    def test_clean_tasks_are_not_read(self):
        with mock.patch.object(records.Records, "repair", autospec=True,
                               side_effect=records.Records.repair) as spy:
            self.note("T2")
            self.assertEqual([c.args[1] for c in spy.call_args_list], ["T2"])


class FaultyOtherTask(Base):
    """A fault that is not a torn tail: never repaired, never committed, never in the way."""

    def test_damaged_task_with_a_torn_tail(self):
        head = self.raw("T1")
        bad = head.replace(b'"seq":2', b'"seq":7', 1) + b'{"actor":{"id"'
        self.put("T1", bad, "wb")
        self.note("T2", "goes on")
        self.assertEqual(self.types("T2")[-1], "note.added")
        self.assertEqual(self.raw("T1"), bad)
        self.assertEqual(self.rec.committed("T1"), head)
        self.assertEqual(self.rec.committed("T2"), self.raw("T2"))
        with self.assertRaises(records.RecordError):
            self.note("T1")
        self.assertFalse(any("repairable" in p for p in self.problems() if "T1" in p))
        self.put("T1", head, "wb")       # a human restores the file: the task works again
        self.note("T1")
        self.assertEqual(self.problems(), [])


class KillDuringCrossRepair(Base):
    def kill_t2_writer(self, point):
        proc, mark = k.spawn(os.path.dirname(self.root), {
            "root": self.root, "cfg": self.cfg, "actor": h.MANAGER, "op": "notes", "task": "T2",
            "count": 1, "tag": "x"}, fault=point)
        k.kill_at(self, proc, mark, point)

    def test_kill_before_and_after_the_first_repair(self):
        for point in ("repairing", "repaired"):
            with self.subTest(point=point):
                n1, n3 = len(self.types("T1")), len(self.types("T3"))
                self.put("T1", b'{"actor":{"id"')
                self.put("T3", b'{"actor":{"id"')
                self.kill_t2_writer(point)
                self.note("T2", "after")
                self.assertEqual(self.types("T1")[n1:], ["record.repaired"])
                self.assertEqual(self.types("T3")[n3:], ["record.repaired"])
                self.assertEqual(self.problems(), [])


class CheckHints(Base):
    HINT = "repairable: the next write to any task fixes it"

    def test_half_character_is_reported_not_a_crash(self):
        data = self.batch("T1", ["zrób"])
        self.put("T1", data[:data.index("ó".encode()) + 1])
        c1 = [str(p) for p in invariants.check_c1(self.root, self.cfg)]
        self.assertEqual(len(c1), 1)
        self.assertIn(self.HINT, c1[0])
        self.assertEqual(invariants.check_c11(self.root, self.cfg), [])

    def test_no_hint_when_the_next_write_does_not_fix_it(self):
        path = os.path.join(self.rec.task_dir("T1"), "task.md")
        with open(path, "a") as f:
            f.write("edited by hand\n")
        c5 = [str(p) for p in invariants.check_c5(self.root, self.cfg)]
        self.assertEqual(len(c5), 1)
        self.assertNotIn(self.HINT, c5[0])

    def test_no_hint_when_the_half_line_is_already_committed(self):
        self.put("T1", b'{"actor":{"id"')     # a record from before this fix
        h.git(self.rec.path, "add", "-A")
        h.git(self.rec.path, "commit", "-q", "-m", "T2: note.added")
        c1 = [str(p) for p in invariants.check_c1(self.root, self.cfg)]
        self.assertEqual(len(c1), 1)
        self.assertNotIn(self.HINT, c1[0])
        self.assertIn("already committed", c1[0])
        self.note("T2")                       # other tasks still work, and T1 is left alone
        with self.assertRaises(records.RecordError):
            self.note("T1")


if __name__ == "__main__":
    unittest.main()
