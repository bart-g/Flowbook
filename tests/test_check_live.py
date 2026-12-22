"""T15: `flowbook check --live` (reconcile) on the fake backend. It reports and never fixes."""

import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

import record_helpers as h
from t05_fixtures import FIXTURE

from flowbook import live, ops
from flowbook import records as R
from flowbook.adapters import Unavailable, herdr_read
from flowbook.adapters.herdr import HerdrBackend, HerdrError
from flowbook.adapters.herdr_fake import FakeHerdr
from flowbook.verbs import check

import adapter_fixture as F

ROOT = Path(__file__).resolve().parent.parent


def worker(root, cfg, wid):
    return h.ctx(root, cfg, {"kind": "worker", "id": wid})


class World(unittest.TestCase):
    """A project with T1 running (worker fb-a) and T2 ready (worker fb-b), each in its own git
    worktree, and a fake backend where both worktrees have an open workspace and no agent."""

    def setUp(self):
        self.p = h.TempProject().__enter__()
        self.root, self.cfg = self.p.root, self.p.cfg
        base = self.p.repos[0]["base"]
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.fake = FakeHerdr()
        self.b = HerdrBackend(self.fake, poll_s=0)
        self.wt, self.ws = {}, {}
        for task, wid in (("T1", "fb-a"), ("T2", "fb-b")):
            wt = self.add_worktree(task.lower())
            self.wt[task] = wt
            repos = [dict(self.p.repos[0], worktree=wt, branch=task.lower())]
            h.new_task(self.m, task, repos, worker=wid)
            self.ws[task] = self.open_workspace(wt, task.lower())
        ops.stage_start(worker(self.root, self.cfg, "fb-a"), "T1")
        self.events = None

    def tearDown(self):
        self.p.__exit__(None, None, None)

    # -- world helpers --------------------------------------------------------------------------
    def add_worktree(self, name):
        path = os.path.join(os.path.dirname(self.root), "wt", name)
        h.git(self.root, "worktree", "add", "-q", "-b", name, path)
        return os.path.realpath(path)

    def open_workspace(self, path, branch):
        ws = self.fake.call("workspace.create", {"cwd": path})["workspace"]["workspace_id"]
        self.fake.worktrees[path] = {"branch": branch, "base": "main", "dirty": False, "ws": ws}
        return ws

    def spawn(self, name, task=None, path=None):
        path = path or self.wt[task]
        ws = self.ws.get(task) or self.open_workspace(path, name)
        return self.b.spawn(name, model="haiku", actor=f"worker:{name}", workspace=ws, path=path,
                            **F.start(path, task or "T9"))

    def write_events(self, at=None):
        """The release events as a recorder would write them; `at`: the time of each, in epoch s."""
        self.events = os.path.join(os.path.dirname(self.root), "events.jsonl")
        with open(self.events, "w") as f:
            for ev in self.fake.events:
                f.write(json.dumps({"t": at or time.time(), "msg": ev}) + "\n")

    def write_lines(self, *lines):
        self.events = os.path.join(os.path.dirname(self.root), "events.jsonl")
        Path(self.events).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def close(self, task):
        hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        ops.append(hu, task, "task.cancelled", {"reason": "test"})

    def main(self, quiet=False):
        out = io.StringIO()
        with mock.patch.object(live, "find_view", return_value=self.view), \
                mock.patch.object(live.config, "validate_project", return_value=(self.cfg, [])), \
                contextlib.redirect_stdout(out):
            code = live.main(Path(self.root), self.events, quiet)
        return code, out.getvalue()

    def view(self, repos, events_path):
        return herdr_read.live_view(repos, events_path, backend=HerdrBackend(self.fake, poll_s=0))

    def report(self):
        return live.collect(Path(self.root), self.cfg, self.view, self.events)

    def codes(self):
        return [p.code for p in self.report().problems]


class Clean(World):
    def test_matching_world_has_no_mismatch(self):
        self.spawn("fb-a", "T1")
        r = self.report()
        self.assertEqual([], [str(p) for p in r.problems])
        t1 = next(line for line in r.lines if line.startswith("TASK T1 "))
        self.assertIn("running", t1)
        self.assertIn("agent fb-a idle", t1)


class Mismatches(World):
    def test_running_task_without_agent(self):
        self.assertIn("live.no_agent", self.codes())

    def test_release_event_for_running_task(self):
        self.spawn("fb-a", "T1")
        self.fake.kill("fb-a")
        self.write_events()
        codes = self.codes()
        self.assertIn("live.released_running", codes)
        self.assertIn("live.no_agent", codes)

    def test_release_checks_are_a_note_without_events(self):
        """Not requested is not skipped (manager decision, 2026-12-20)."""
        r = self.report()
        self.assertEqual([], r.skipped)
        notes = [line for line in r.lines if "not checked: no --events file" in line]
        self.assertEqual(1, len(notes), r.lines)
        self.assertIn("live.released_running", notes[0])
        self.assertIn("live.reused_pane", notes[0])

    def test_agent_alive_but_task_closed(self):
        """Spec 8.6: after a cancel or a close the manager stops the worker's session."""
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", "T2")
        self.close("T2")
        r = self.report()
        self.assertEqual(["live.agent_not_running"], [p.code for p in r.problems])
        self.assertEqual("tasks/T2", r.problems[0].where)
        self.assertIn("cancelled", r.problems[0].message)

    def test_live_worker_of_an_open_task_is_healthy(self):
        """B1: sessions continue by default, so a worker waits between stages and at a gate."""
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", "T2")                                        # no stage started yet
        self.assertEqual([], self.codes())
        ops.attempt_abort(self.m, "T1", "test")                         # ready, between attempts
        self.assertEqual([], self.codes())
        real = live.load_tasks
        for state in ("gate", "shipped"):
            def tasks(*a, state=state):
                return [dict(t, state=state, attempt=None) for t in real(*a)]
            with self.subTest(state), mock.patch.object(live, "load_tasks", tasks):
                self.assertEqual([], self.codes())

    def test_worker_kept_for_a_follow_up_task_in_the_same_worktree(self):
        self.spawn("fb-a", "T1")
        self.close("T2")
        h.new_task(self.m, "T4", [dict(self.p.repos[0], worktree=self.wt["T2"], branch="t2")],
                   worker="fb-b")
        self.spawn("fb-b", "T2")
        self.assertEqual([], self.codes())

    def test_release_older_than_the_current_attempt_is_ignored(self):
        """S1: crash, abort, attempt 2 with a new agent: the old release is history."""
        self.spawn("fb-a", "T1")
        self.fake.kill("fb-a")
        self.write_events(at=time.time() - 60)
        ops.attempt_abort(self.m, "T1", "crashed")
        ops.stage_start(worker(self.root, self.cfg, "fb-a"), "T1")
        self.spawn("fb-a", "T1")
        self.assertEqual([], self.codes())
        self.write_events(at=time.time() + 5)                           # a newer one still counts
        self.assertEqual(["live.released_running"], self.codes())

    def test_release_without_a_time_is_a_skip(self):
        self.spawn("fb-a", "T1")
        self.fake.kill("fb-a")
        self.write_lines(*(json.dumps(ev) for ev in self.fake.events))
        self.spawn("fb-a", "T1")
        r = self.report()
        self.assertEqual([], r.problems)
        self.assertTrue(any(x.startswith("SKIP live.released_running") for x in r.skipped), r.skipped)

    def test_worktree_folder_deleted_by_hand(self):
        """`git worktree list` still names it, as prunable."""
        self.spawn("fb-a", "T1")
        shutil.rmtree(self.wt["T2"])
        self.assertEqual(["live.task_no_worktree"], self.codes())

    def test_worker_name_in_another_project_is_ignored(self):
        """S7: the name alone says nothing; here for a ready, a running and a closed task."""
        other = os.path.realpath(tempfile.mkdtemp(dir=os.path.dirname(self.root)))
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", path=other)
        self.assertEqual([], self.codes())
        self.close("T2")
        self.assertEqual([], self.codes())
        self.fake.kill("fb-a")
        self.spawn("fb-a", path=other)
        self.assertEqual(["live.no_agent"], self.codes())

    def test_path_in_another_case_is_the_same_folder(self):
        """S5: on a case-insensitive disk the spelling of a path does not matter."""
        self.spawn("fb-a", "T1")
        upper = os.path.join(os.path.dirname(self.wt["T1"]).replace("/wt", "/WT"), "T1")
        if not os.path.isdir(upper):
            self.skipTest("case-sensitive file system")
        for pane in self.fake.panes.values():
            if pane["cwd"] == self.wt["T1"]:
                pane["cwd"] = upper
        self.assertEqual([], self.codes())

    def test_one_crash_is_not_called_a_restart(self):
        """N1: another agent of the server is alive, so the server did not restart."""
        other = os.path.realpath(tempfile.mkdtemp(dir=os.path.dirname(self.root)))
        self.spawn("someone", path=other)
        self.assertEqual(["live.no_agent"], self.codes())

    def test_worktree_on_disk_with_no_task(self):
        self.spawn("fb-a", "T1")
        self.add_worktree("stray")
        self.assertEqual(["live.worktree_no_task"], self.codes())

    def test_task_with_no_worktree(self):
        self.spawn("fb-a", "T1")
        h.git(self.root, "worktree", "remove", self.wt["T2"])
        self.assertEqual(["live.task_no_worktree"], self.codes())

    def test_two_agents_on_one_task(self):
        self.spawn("fb-a", "T1")
        self.spawn("helper", "T1")
        codes = self.codes()
        self.assertIn("live.two_agents", codes)

    def test_agent_in_pane_whose_last_agent_was_killed(self):
        pane = self.spawn("fb-a", "T1")["pane"]
        self.fake.kill("fb-a")
        self.write_events()
        # The adapter never starts an agent in a given pane; a person did it by hand.
        self.fake.call("agent.start", {"name": "fb-a", "kind": "claude", "pane_id": pane})
        codes = self.codes()
        self.assertIn("live.reused_pane", codes)
        self.assertNotIn("live.no_agent", codes)

    def test_agent_of_a_task_outside_its_worktree(self):
        self.spawn("fb-a", path=self.root)
        codes = self.codes()
        self.assertIn("live.agent_elsewhere", codes)
        self.assertIn("live.no_agent", codes)

    def test_agent_in_a_project_worktree_with_no_task(self):
        self.spawn("fb-a", "T1")
        stray = self.add_worktree("stray")
        self.spawn("stray", path=stray)
        r = self.report()
        self.assertEqual(["live.agent_unknown", "live.worktree_no_task"],
                         sorted(p.code for p in r.problems))
        self.assertEqual({"warning"}, {p.severity for p in r.problems})     # N6

    def test_running_task_whose_workspace_is_closed(self):
        self.fake.worktrees[self.wt["T1"]]["ws"] = None
        self.assertIn("live.no_workspace", self.codes())

    def test_agents_outside_the_project_are_not_checked(self):
        self.spawn("fb-a", "T1")
        other = tempfile.mkdtemp(dir=os.path.dirname(self.root))
        self.spawn("someone", path=os.path.realpath(other))
        self.assertEqual([], self.codes())

    def test_every_message_says_what_to_do(self):
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", "T2")
        self.spawn("helper", "T1")
        self.close("T2")
        self.add_worktree("stray")
        for p in self.report().problems:
            self.assertEqual(1, len(str(p).splitlines()), str(p))
            self.assertRegex(p.message, r"(?i)\b(run|record|stop|check|ask|remove|start|read)\b")


class ServerRestart(World):
    def test_restart_is_reported(self):
        self.spawn("fb-a", "T1")
        self.fake.restart()
        r = self.report()
        codes = [p.code for p in r.problems]
        self.assertIn("live.agents_all_gone", codes)
        self.assertIn("live.no_agent", codes)
        # layout and ids survive: the workspace of T1 is still named in the state line
        t1 = next(line for line in r.lines if line.startswith("TASK T1 "))
        self.assertIn(self.ws["T1"], t1)
        self.assertIn("agent fb-a gone", t1)


class ReadOnly(World):
    def tree(self, path):
        out = {}
        for d, _, files in os.walk(path):
            for f in files:
                p = os.path.join(d, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, path)] = fh.read()
        return out

    def marks(self, path):
        """Inode, change times and size of every file and folder: a rewrite with the same bytes
        changes them (S6)."""
        out = {}
        for d, _, files in os.walk(path):
            for p in [d] + [os.path.join(d, f) for f in files]:
                s = os.lstat(p)
                out[os.path.relpath(p, path)] = (s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)
        return out

    def test_a_rewrite_with_the_same_bytes_is_noticed(self):
        """The proof itself: `marks` sees what a comparison of bytes does not."""
        records = os.path.join(self.root, self.cfg["records"]["path"])
        rec = R.Records(R.settings(self.cfg, self.root))
        before, tree = self.marks(records), self.tree(records)
        live.board.write(rec)
        self.assertEqual(tree, self.tree(records))
        self.assertNotEqual(before, self.marks(records))

    def fake_state(self):
        return copy.deepcopy({k: v for k, v in vars(self.fake).items() if k != "calls"})

    def test_records_and_backend_are_byte_identical(self):
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", "T2")
        self.spawn("helper", "T1")
        self.add_worktree("stray")
        self.fake.kill("helper")
        self.write_events()
        records = os.path.join(self.root, self.cfg["records"]["path"])
        before, state, n = self.tree(records), self.fake_state(), len(self.fake.calls)
        marks = self.marks(records)
        with mock.patch.object(R.Records, "lock", side_effect=AssertionError("took the lock")):
            self.assertTrue(self.report().problems)
        self.assertEqual(marks, self.marks(records))
        self.assertEqual(before, self.tree(records))
        self.assertEqual(state, self.fake_state())
        used = {m for m, _ in self.fake.calls[n:]}
        self.assertLessEqual(used, {"ping", "session.snapshot", "worktree.list"})
        self.assertFalse(any(p.get("trust_repository") for _, p in self.fake.calls[n:]))


class Skips(World):
    """S4: a check that did not run never looks like a pass. Exit codes: 0 all checked and clean,
    1 a mismatch, 2 could not check, 3 clean but a check that should have run could not."""

    def setUp(self):
        super().setUp()
        self.spawn("fb-a", "T1")

    def test_exit_codes_and_quiet(self):
        code, out = self.main()                 # a healthy project, no --events
        self.assertEqual(0, code)
        self.assertEqual(1, out.count("not checked: no --events file"))
        self.assertNotIn("SKIP", out)
        self.assertEqual((0, ""), self.main(quiet=True))
        self.write_lines("")
        self.assertEqual((0, ""), self.main(quiet=True))
        self.add_worktree("stray")                                      # N6: a warning only
        code, out = self.main(quiet=True)
        self.assertEqual(0, code)
        self.assertIn("WARN live.worktree_no_task", out)
        self.fake.kill("fb-a")
        self.assertEqual(1, self.main()[0])

    def test_failed_backend_worktree_list(self):
        self.write_lines("")
        for reply in (HerdrError("not_a_repo", "x"), {"worktrees": "x"}, {"worktrees": [1]}, {}):
            with self.subTest(str(reply)), mock.patch.object(
                    self.fake, "m_worktree_list", create=True,
                    **({"side_effect": reply} if isinstance(reply, Exception)
                       else {"return_value": reply})):
                code, out = self.main(quiet=True)
                self.assertEqual(3, code, out)
                self.assertIn("SKIP live.no_workspace", out)

    def test_failed_git_worktree_list(self):
        self.write_lines("")
        tasks = live.load_tasks(Path(self.root), self.cfg)      # its own git calls must work
        with mock.patch.object(live, "load_tasks", return_value=tasks), \
                mock.patch.object(live.subprocess, "run",
                                  side_effect=subprocess.TimeoutExpired("git", 1)):
            code, out = self.main(quiet=True)
        self.assertEqual(3, code, out)
        self.assertIn("SKIP live.worktree_no_task", out)

    def test_unreadable_record(self):
        self.write_lines("")
        p = os.path.join(self.root, self.cfg["records"]["path"], "tasks", "T2", "events.jsonl")
        Path(p).write_text(Path(p).read_text().replace("Example", "Exbmple"))
        code, out = self.main(quiet=True)
        self.assertEqual(3, code, out)
        self.assertIn("SKIP live.task tasks/T2", out)

    def test_agent_of_the_task_with_no_folder(self):
        self.write_lines("")
        self.fake.panes[self.fake.agents["fb-a"]["pane"]]["cwd"] = None
        code, out = self.main(quiet=True)
        self.assertEqual(3, code, out)
        self.assertIn("SKIP live.no_agent tasks/T1", out)


class BadReplies(World):
    """S2 and S3: a reply of the wrong shape is one error line, never a traceback or 'no agents'."""

    def test_snapshot_shapes(self):
        good = self.fake.m_session_snapshot()["snapshot"]
        bad = [{}, [], None, "x", {"snapshot": None}, {"snapshot": []}, {"snapshot": [1, 2]},
               {"snapshot": {}}]
        bad += [{"snapshot": dict(good, **{k: v})} for k in ("agents", "workspaces")
                for v in ("x", {"a": 1}, None, [1])]
        bad += [{"snapshot": {k: v for k, v in good.items() if k != gone}}
                for gone in ("agents", "workspaces")]
        bad += [{"snapshot": dict(good, agents=[{"name": "fb-a", "pane_id": 5}])},
                {"snapshot": dict(good, workspaces=[{"workspace_id": "w1", "worktree": "x"}])}]
        for reply in bad:
            with self.subTest(str(reply)[:60]), \
                    mock.patch.object(self.fake, "m_session_snapshot", return_value=reply):
                self.one_error("live.backend")

    def test_ping_shapes(self):
        for reply in ([], "x", {"protocol": "x"}, {"protocol": None}):
            with self.subTest(str(reply)), \
                    mock.patch.object(self.fake, "m_ping", return_value=reply):
                self.one_error("live.backend")

    def test_anything_unexpected_is_one_line(self):
        with mock.patch.object(live, "reconcile", side_effect=KeyError("boom\nsecond line")):
            self.one_error("live.failed")

    def test_events_file_lines(self):
        """N2. A line that is no release (another event, a reply) is fine; a broken one is not."""
        for line in ('{"msg": 5}', "5", "[]", "{", '{"event": "pane_agent_detected", "data": '
                     '{"released": true, "pane_id": 5}}'):
            with self.subTest(line):
                self.write_lines('{"event": "other", "data": {}}', '{"id": "1", "result": {}}', line)
                self.assertIn("line 3", self.one_error("live.events"))
        self.write_lines('{"event": "other", "data": {}}', '{"id": "1", "result": {}}')
        self.report()
        self.events = os.path.join(self.root, "missing.jsonl")
        self.one_error("live.events")

    def one_error(self, code):
        rc, out = self.main()
        self.assertEqual(2, rc, out)
        self.assertEqual(1, len(out.splitlines()), out)
        self.assertTrue(out.startswith(f"ERROR {code} "), out)
        return out


class FakeReleases(World):
    def test_a_release_reaches_the_log_and_the_streams_but_a_restart_does_not(self):
        """The merged fake (T15 log, T28 streams) has one release path."""
        self.spawn("fb-a", "T1")
        self.spawn("fb-b", "T2")
        sent = []
        with mock.patch.object(self.fake, "_emit", side_effect=lambda ev, data: sent.append(data)):
            self.fake.kill("fb-a")
            self.assertEqual(1, len(self.fake.events))
            self.assertEqual(1, sum(d.get("released") is True for d in sent))
            sent.clear()
            self.fake.restart()
        self.assertEqual(1, len(self.fake.events))
        self.assertEqual([], sent)
        self.assertEqual({}, self.fake.agents)


class KilledManager(World):
    """The manager session is gone. A new one learns the whole state from `check --live` alone."""

    def run_check(self):
        out = io.StringIO()
        args = Namespace(dir=self.root, quiet=False, live=True, events=self.events)
        with mock.patch.object(live, "find_view", return_value=self.view), \
                mock.patch.object(live.config, "validate_project", return_value=(self.cfg, [])), \
                contextlib.redirect_stdout(out):
            code = check.run(args)
        return code, out.getvalue()

    def test_new_manager_learns_the_state(self):
        self.spawn("mgr", path=self.root)       # the manager runs in the main checkout
        self.spawn("fb-a", "T1")
        wt3 = self.wt["T3"] = self.add_worktree("t3")
        h.new_task(self.m, "T3", [dict(self.p.repos[0], worktree=wt3, branch="t3")], worker="fb-c")
        self.ws["T3"] = self.open_workspace(wt3, "t3")
        ops.stage_start(worker(self.root, self.cfg, "fb-c"), "T3")
        self.spawn("fb-c", "T3")
        self.fake.kill("fb-c")                   # T3's worker crashed
        self.fake.kill("mgr")                    # then the manager was killed
        self.write_events()
        code, out = self.run_check()
        self.assertNotEqual(0, code)
        lines = out.splitlines()
        task = {line.split()[1]: line for line in lines if line.startswith("TASK ")}
        self.assertEqual({"T1", "T2", "T3"}, set(task))
        self.assertIn("running", task["T1"])
        self.assertIn("agent fb-a idle", task["T1"])
        self.assertIn("ready", task["T2"])
        self.assertIn("agent fb-c gone", task["T3"])
        mismatches = [line for line in lines if line.startswith("ERROR live.")]
        self.assertTrue(any("live.no_agent tasks/T3" in m for m in mismatches), out)
        self.assertTrue(any("live.released_running tasks/T3" in m for m in mismatches), out)
        self.assertFalse(any("T1" in m or "T2" in m for m in mismatches), out)
        self.assertFalse(any("mgr" in m for m in mismatches), out)
        self.assertEqual((code, out), self.run_check())    # it assumed nothing and changed nothing


class Cli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "project"
        shutil.copytree(FIXTURE, self.project)

    def tearDown(self):
        self._tmp.cleanup()

    def run_check(self, **kw):
        out = io.StringIO()
        args = Namespace(dir=str(self.project), quiet=False, **kw)
        with contextlib.redirect_stdout(out):
            code = check.run(args)
        return code, out.getvalue()

    def test_plain_check_is_unchanged(self):
        with mock.patch.object(live, "main", side_effect=AssertionError("live ran")):
            code, out = self.run_check()
            self.assertEqual((code, out), self.run_check(live=False, events=None))
        self.assertNotIn("live", out)

    def test_events_without_live_says_it_is_ignored(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = self.run_check(live=False, events="x.jsonl")
        self.assertEqual(self.run_check(), (code, out))
        self.assertIn("--events is ignored without --live", err.getvalue())

    def test_exit_code_of_check_and_live_together(self):
        for errors, seen, want in ((0, 0, 0), (0, 3, 3), (1, 3, 1), (1, 0, 1), (1, 2, 2), (0, 1, 1)):
            probs = [live.Problem("C1.chain", "x", "y")] * errors
            with self.subTest((errors, seen)), mock.patch.object(live, "main", return_value=seen), \
                    mock.patch.object(check.invariants, "run_all", return_value=(probs, [])):
                self.assertEqual(want, self.run_check(live=True, events=None)[0])

    def test_no_backend_is_one_line_and_non_zero(self):
        with mock.patch.object(live, "find_view",
                               return_value=mock.Mock(side_effect=Unavailable("down"))):
            code, out = self.run_check(live=True, events=None)
        self.assertNotEqual(0, code)
        self.assertEqual(1, sum("live.backend" in line for line in out.splitlines()), out)

    def test_no_backend_from_the_installed_command(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FLOWBOOK_", "HERDR_"))}
        env.update(HERDR_SOCKET_PATH=os.path.join(self._tmp.name, "no.sock"),
                   PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-m", "flowbook", "check", "--live", "--dir",
                            str(self.project)], capture_output=True, text=True, env=env,
                           timeout=60, cwd=self._tmp.name)
        self.assertNotEqual(0, r.returncode)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(1, sum("live.backend" in line for line in r.stdout.splitlines()),
                         r.stdout + r.stderr)

    def test_the_backend_view_is_found_by_discovery(self):
        self.assertIs(herdr_read.live_view, live.find_view())


if __name__ == "__main__":
    unittest.main()
