"""T28: the one-shot watcher on the fake Herdr, with a fake clock.

Each test builds a world, schedules changes at fake times, and runs the watcher once. The fake
stream, like Herdr (T02), sends status events only for panes named when it subscribed, sends the
global agent-detected events to every stream, and ends silently when the server stops.
"""

import ast
import io
import json
import os
import shlex
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from flowbook.adapters import herdr_events as E
from flowbook.adapters import watch as W
from flowbook.adapters.herdr import HerdrBackend, HerdrError, Unreachable
from flowbook.adapters.herdr_fake import SCREENS, FakeHerdr

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)


def screen(name):
    with open(os.path.join(HERE, "fixtures", "screens", name), encoding="utf-8") as f:
        return f.read()


IDLE = screen("r2-quiet-end.txt")
WORKING = screen("r2-quiet-46.txt")
BACKGROUND = screen("r2-bg-9.txt")
BOX = "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  ⏸ manual mode on\n"
GATE = "⏺ T1: stage done; gate requested: plan\n\nSTATUS: waiting\nDONE: plan\nNEXT: gate\n" + BOX
ASKS = "⏺ T1: blocked\n\nSTATUS: blocked\nDONE: question 1\nNEXT: answer it\n" + BOX
DONE = "⏺ ok\n\nSTATUS: done\nDONE: tests\nNEXT: review\n" + BOX
READ_ONLY = {"ping", "agent.list", "agent.read", "events.subscribe"}


class Clock:
    def __init__(self):
        self.now = 0.0
        self.plan = []

    def __call__(self):
        return self.now

    def at(self, t, fn):
        self.plan.append((t, fn))
        self.plan.sort(key=lambda p: p[0])

    def advance(self, dt, until=None):
        """Move time on by dt, running what is due; stop early once until() is true."""
        end = self.now + max(dt, 0.001)
        while self.plan and self.plan[0][0] <= end:
            t, fn = self.plan.pop(0)
            self.now = max(self.now, t)
            fn()
            if until and until():
                return
        self.now = end


class World(unittest.TestCase):
    def setUp(self):
        self.fake = FakeHerdr()
        self.clock = Clock()
        self.fake.waiter = self.clock.advance
        self.ops = E.HerdrEvents(HerdrBackend(self.fake, poll_s=0))

    def start(self, name, status="working", text=None):
        ws, pane = self.fake._new_ws("/r/" + name)
        self.fake.m_agent_start(name, "claude", pane)
        self.fake._set(name, status, text if text is not None else WORKING)
        return pane

    def at(self, t, name, status, text):
        self.clock.at(t, lambda: self.fake._set(name, status, text))

    def watch(self, **kw):
        kw.setdefault("prefixes", ("f",))
        kw.setdefault("idle_s", 60)
        kw.setdefault("poll_s", 30)
        kw.setdefault("max_s", 3600)
        w = W.Watcher(self.ops, clock=self.clock, sleep=self.clock.advance,
                      wall=lambda: 1.8e9 + self.clock.now, **kw)
        out = w.run()
        self.assertEqual(set(out), {"reason", "agent", "state", "screen", "seq", "detail",
                                    "waited_s", "next"})
        self.assertTrue(all(s.closed or s.ended for s in self.fake.streams))   # no stream left open
        self.assertLessEqual(set(self.fake.methods()), READ_ONLY)
        self.assertEqual(self.fake.approved, 0)
        return out

    def resume(self, out):
        """The arguments of the next run, read from `next` the way the command line reads them."""
        a = W.parser().parse_args(shlex.split(out["next"]))
        return {"agents": dict(a.agent), "seen": dict(a.seen), "since": dict(a.since)}

    def status_events_for(self, pane):
        return [e for s in self.fake.streams for e in s.sent
                if e["event"] == "pane.agent_status_changed" and e["data"]["pane_id"] == pane]


class Wakes(World):
    def test_gate_on_a_turn_end(self):
        self.start("fa")
        self.at(5, "fa", "done", GATE)
        out = self.watch()
        self.assertEqual((out["reason"], out["agent"], out["state"], out["screen"]),
                         ("gate", "fa", "done", "gate"))
        self.assertLess(out["waited_s"], 6)

    def test_question_from_the_worker_report(self):
        self.start("fa")
        self.at(5, "fa", "idle", ASKS)
        out = self.watch()
        self.assertEqual((out["reason"], out["screen"]), ("question", "question"))

    def test_each_dialog_is_a_question(self):
        for kind in ("permission", "survey", "trust"):
            with self.subTest(kind=kind):
                self.setUp()
                self.start("fa")
                self.at(3, "fa", "blocked", SCREENS[kind])
                out = self.watch()
                self.assertEqual((out["reason"], out["state"], out["screen"]),
                                 ("question", "agent_waiting_input", kind))

    def test_a_dialog_behind_a_false_idle_is_a_question(self):
        self.start("fa")
        self.clock.at(4, lambda: self.fake.stale_idle("fa"))
        out = self.watch()
        self.assertEqual((out["reason"], out["state"], out["screen"]),
                         ("question", "idle", "permission"))

    def test_plain_turn_end_wakes_only_when_idle_too_long(self):
        self.start("fa")
        self.at(5, "fa", "done", DONE)
        out = self.watch(idle_s=60)
        self.assertEqual((out["reason"], out["screen"]), ("idle", "idle"))
        self.assertGreaterEqual(out["waited_s"], 65)
        self.assertLess(out["waited_s"], 70)

    def test_unknown_screen_is_reported_as_unknown(self):
        self.start("fa")
        self.at(5, "fa", "idle", "something new\n")
        out = self.watch(idle_s=20)
        self.assertEqual((out["reason"], out["screen"]), ("idle", "unknown"))

    def test_working_never_wakes(self):
        self.start("fa")
        out = self.watch(max_s=500)
        self.assertEqual(out["reason"], "limit")
        self.assertEqual(out["agent"], None)

    def test_a_new_turn_restarts_the_idle_clock(self):
        self.start("fa")
        self.at(5, "fa", "done", DONE)
        self.at(50, "fa", "working", WORKING)
        self.at(60, "fa", "done", DONE)
        out = self.watch(idle_s=60)
        self.assertEqual(out["reason"], "idle")
        self.assertGreaterEqual(out["waited_s"], 120)


class ReviewFixes(World):
    def test_seen_wake_is_not_repeated_but_others_are_found(self):
        self.start("fa", "done", GATE)
        first = self.watch()
        self.assertEqual((first["reason"], first["agent"]), ("gate", "fa"))
        self.start("fb")
        self.at(20, "fb", "blocked", SCREENS["permission"])
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"]), ("question", "fb"))

    def test_seen_agent_wakes_again_after_it_changes(self):
        self.start("fa", "done", GATE)
        first = self.watch()
        self.at(10, "fa", "working", WORKING)
        self.at(15, "fa", "done", ASKS)
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"]), ("question", "fa"))

    def test_seen_agent_gone_is_still_a_crash(self):
        self.start("fa", "done", GATE)
        first = self.watch()
        self.clock.at(10, lambda: self.fake.kill("fa"))
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"]), ("crash", "fa"))

    def test_a_dialog_while_the_state_reads_unknown(self):
        self.start("fa")
        self.at(5, "fa", "unknown", SCREENS["permission"])
        out = self.watch(max_s=500)
        self.assertEqual((out["reason"], out["state"], out["screen"]),
                         ("question", "unknown", "permission"))

    def test_unknown_state_without_a_dialog_never_wakes(self):
        self.start("fa")
        self.at(5, "fa", "unknown", IDLE)
        self.assertEqual(self.watch(idle_s=30, max_s=300)["reason"], "limit")

    def test_a_turn_end_read_before_the_screen_is_drawn(self):
        self.start("fa")
        self.at(5, "fa", "done", WORKING)
        self.clock.at(6, lambda: self.fake.panes[self.fake.agents["fa"]["pane"]].update(screen=GATE))
        out = self.watch(poll_s=30)
        self.assertEqual(out["reason"], "gate")
        self.assertLess(out["waited_s"], 10)

    def test_a_passing_server_error_is_retried(self):
        self.start("fa", "done", GATE)
        real, calls = self.fake.m_agent_list, []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise HerdrError("internal", "try again")
            return real()
        self.fake.m_agent_list = flaky
        self.assertEqual(self.watch()["reason"], "gate")


class BetweenRuns(World):
    """The manager acts between two runs; what changes then must not be lost (review B2, S8)."""

    def gate_run(self):
        self.start("fa", "done", GATE)
        self.start("fb")
        first = self.watch()
        self.assertEqual((first["reason"], first["agent"]), ("gate", "fa"))
        return first

    def test_next_names_every_watched_agent_also_those_not_looked_at_yet(self):
        first = self.gate_run()
        self.assertEqual(first["next"], f"--seen fa:{first['seq']}:gate:w1:p1 --agent fb:w2:p2")

    def test_a_worker_that_dies_between_two_runs_is_a_crash(self):
        first = self.gate_run()
        self.fake.kill("fb")
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", "fb", "gone"))
        self.assertLess(out["waited_s"], 1)
        again = self.watch(max_s=100, **self.resume(out))       # reported once, not for ever
        self.assertEqual(again["reason"], "limit")

    def test_the_seen_worker_that_dies_between_two_runs_is_a_crash(self):
        first = self.gate_run()
        self.fake.kill("fa")
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"]), ("crash", "fa"))

    def test_two_workers_gone_are_reported_one_after_the_other(self):
        first = self.gate_run()
        self.fake.kill("fa")
        self.fake.kill("fb")
        one = self.watch(**self.resume(first))
        two = self.watch(**self.resume(one))
        self.assertEqual([one["agent"], two["agent"]], ["fa", "fb"])
        self.assertEqual(two["next"], "")

    def test_a_worker_restarted_in_another_pane_between_runs_is_a_crash_once(self):
        first = self.gate_run()
        self.fake.kill("fb")
        self.start("fb")
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"]), ("crash", "fb"))
        self.assertIn("another pane", out["detail"])
        self.assertEqual(self.watch(max_s=100, **self.resume(out))["reason"], "limit")

    def test_limit_also_carries_the_agents(self):
        self.start("fa")
        out = self.watch(max_s=100)
        self.assertEqual((out["reason"], out["next"]), ("limit", "--agent fa:w1:p1"))
        self.fake.kill("fa")
        self.assertEqual(self.watch(**self.resume(out))["reason"], "crash")

    def test_an_unreachable_server_keeps_the_expected_agents(self):
        first = self.gate_run()
        self.fake.drop()
        out = self.watch(down_s=20, **self.resume(first))
        self.assertEqual((out["state"], out["next"]), ("unreachable", first["next"]))

    def test_every_gate_still_waiting_stays_quiet_over_many_runs(self):
        first = self.gate_run()
        self.fake._set("fb", "done", ASKS)
        second = self.watch(**self.resume(first))
        self.assertEqual((second["reason"], second["agent"]), ("question", "fb"))
        self.assertEqual(self.watch(max_s=100, **self.resume(second))["reason"], "limit")

    def test_a_new_dialog_with_the_same_seq_wakes_a_seen_agent(self):
        first = self.gate_run()
        self.fake.panes[self.fake.agents["fa"]["pane"]]["screen"] = SCREENS["permission"]
        out = self.watch(**self.resume(first))
        self.assertEqual((out["reason"], out["agent"], out["screen"], out["seq"]),
                         ("question", "fa", "permission", first["seq"]))


class SlowServer(World):
    """No call may carry a run past --max-s (review N7)."""

    def test_the_deadline_holds_when_every_call_is_slow(self):
        for delay in (20, 45, 10000):
            with self.subTest(delay=delay):
                self.setUp()
                for n in ("fa", "fb", "fc"):
                    self.start(n, "done", DONE)
                self.clock.at(50, lambda: setattr(self.fake, "delay", delay))
                out = self.watch(max_s=100, idle_s=90, down_s=90)
                self.assertIn(out["reason"], ("limit", "idle"))
                self.assertLessEqual(out["waited_s"], 101)

    def test_the_first_call_the_version_check_is_bounded_too(self):
        self.fake.delay = 10000
        out = self.watch(max_s=7)
        self.assertEqual(out["reason"], "limit")
        self.assertLessEqual(out["waited_s"], 8)


class FakeServer(World):
    def test_a_restart_sends_no_release_events(self):
        self.start("fa")
        stream = self.ops.subscribe({self.fake.agents["fa"]["pane"]})
        self.fake.restart()                                      # the server is down: T02
        self.assertEqual((stream.sent, stream.ended, self.fake.agents), ([], True, {}))


class Background(World):
    def test_turn_end_with_a_background_command_is_not_reported(self):
        self.start("fa")
        self.at(5, "fa", "idle", BACKGROUND)             # turn ended, the shell still runs
        self.at(95, "fa", "working", WORKING)            # Claude wakes itself (T02: 89 s later)
        self.at(97, "fa", "idle", GATE)
        out = self.watch(idle_s=30)
        self.assertEqual(out["reason"], "gate")
        self.assertGreaterEqual(out["waited_s"], 97)

    def test_background_end_without_a_new_turn_gets_a_fresh_idle_clock(self):
        self.start("fa")
        self.at(5, "fa", "idle", BACKGROUND)
        self.clock.at(200, lambda: self.fake.panes[self.fake.agents["fa"]["pane"]].update(screen=DONE))
        out = self.watch(idle_s=30)
        self.assertEqual((out["reason"], out["screen"]), ("idle", "idle"))
        self.assertGreaterEqual(out["waited_s"], 230)

    def test_background_too_long_is_idle_with_its_screen(self):
        self.start("fa")
        self.at(5, "fa", "idle", BACKGROUND)
        out = self.watch(idle_s=30, background_s=600)
        self.assertEqual((out["reason"], out["screen"]), ("idle", "background"))
        self.assertGreaterEqual(out["waited_s"], 605)


class BackgroundOverRuns(World):
    """The background clock goes on from run to run (the defaults: 540 s a run, limit 1800 s)."""
    LIMITS = {"idle_s": 300, "max_s": 540, "background_s": 1800}

    def again(self, out, gap=120):
        self.clock.advance(gap)                                  # the manager acts between runs
        return self.watch(**self.LIMITS, **self.resume(out))

    def test_the_third_run_reports_a_hanging_command_once(self):
        self.start("fa", "idle", BACKGROUND)
        one = self.watch(**self.LIMITS)
        two = self.again(one)
        three = self.again(two)
        self.assertEqual([o["reason"] for o in (one, two, three)], ["limit", "limit", "idle"])
        self.assertEqual((three["agent"], three["screen"]), ("fa", "background"))
        self.assertGreaterEqual(self.clock.now, 1800)            # never before the limit
        self.assertLess(self.clock.now, 1835)
        four = self.again(three)
        self.assertEqual([four["reason"], self.again(four)["reason"]], ["limit", "limit"])

    def test_a_reported_command_does_not_make_the_watcher_poll_without_pause(self):
        self.start("fa", "idle", BACKGROUND)
        out = self.watch(**self.LIMITS)
        while self.clock.now < 2 * 1800:                         # past the limit a second time
            out = self.again(out)
        before = len(self.fake.calls)
        self.assertEqual(self.again(out)["reason"], "limit")
        self.assertLess(len(self.fake.calls) - before, 60)       # 540 s, one poll each 30 s

    def test_a_healthy_long_command_is_not_reported(self):
        self.start("fa", "idle", BACKGROUND)
        self.at(1750, "fa", "done", GATE)
        out = self.again(self.again(self.watch(**self.LIMITS)))
        self.assertEqual(out["reason"], "gate")

    def test_a_new_background_command_gets_its_own_clock(self):
        self.start("fa", "idle", BACKGROUND)
        self.at(600, "fa", "idle", BACKGROUND)                   # between two runs: a later turn
        out = self.again(self.again(self.watch(**self.LIMITS)))
        self.assertEqual(out["reason"], "limit")
        self.assertEqual(self.again(out)["reason"], "idle")

    def test_another_worker_s_wake_does_not_restart_the_clock(self):
        self.start("fa", "idle", BACKGROUND)
        self.start("fb")
        self.at(400, "fb", "done", GATE)
        out = self.watch(**self.LIMITS)
        self.assertEqual((out["reason"], out["agent"]), ("gate", "fb"))
        while out["reason"] != "idle":
            out = self.again(out)
            self.assertLess(self.clock.now, 1800 + 120 + 35)     # it may pass between two runs
        self.assertGreaterEqual(self.clock.now, 1800)

    def test_a_worker_with_a_background_command_that_dies_between_runs_is_a_crash(self):
        self.start("fa", "idle", BACKGROUND)
        out = self.watch(**self.LIMITS)
        self.fake.kill("fa")
        out = self.again(out)
        self.assertEqual((out["reason"], out["agent"], out["next"]), ("crash", "fa", ""))


class FoundByThePoll(World):
    def test_a_pane_created_after_the_subscription(self):
        self.start("fa")
        holder = {}

        def spawn_fb():
            holder["pane"] = self.start("fb")
            self.fake.streams[-1].sent.clear()           # no global event either: poll only
            self.fake.streams[-1].queue.clear()
            self.fake._set("fb", "blocked", SCREENS["permission"])
        self.clock.at(10, spawn_fb)
        out = self.watch(poll_s=30)
        self.assertEqual((out["reason"], out["agent"], out["screen"]), ("question", "fb", "permission"))
        self.assertEqual(self.status_events_for(holder["pane"]), [])   # no event reached it
        self.assertGreaterEqual(out["waited_s"], 30)                    # the poll found it

    def test_a_new_pane_gets_its_own_subscription(self):
        self.start("fa")
        self.clock.at(10, lambda: self.start("fb"))
        self.at(25, "fb", "blocked", SCREENS["survey"])
        out = self.watch(poll_s=30)
        self.assertEqual((out["reason"], out["agent"]), ("question", "fb"))
        last = self.fake.calls_subscribed[-1]
        panes = {s.get("pane_id") for s in last}
        self.assertIn(self.fake.agents["fb"]["pane"], panes)
        self.assertLess(out["waited_s"], 26)                            # the event woke it

    def test_a_gap_after_a_dropped_connection(self):
        self.start("fa")
        self.clock.at(5, self.fake.drop)
        self.clock.at(8, lambda: self.fake._set("fa", "blocked", SCREENS["permission"]))
        self.clock.at(12, self.fake.restore)
        out = self.watch()
        self.assertEqual((out["reason"], out["agent"]), ("question", "fa"))
        self.assertGreaterEqual(out["waited_s"], 12)
        self.assertEqual([e for s in self.fake.streams for e in s.sent
                          if e["data"].get("agent_status") == "blocked"], [])

    def test_an_agent_gone(self):
        self.start("fa")
        self.clock.at(7, lambda: self.fake.kill("fa"))
        out = self.watch()
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", "fa", "gone"))

    def test_an_agent_gone_while_disconnected(self):
        self.start("fa")
        self.clock.at(5, self.fake.drop)
        self.clock.at(6, self.fake.restart)
        self.clock.at(9, self.fake.restore)
        out = self.watch()
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", "fa", "gone"))
        self.assertGreaterEqual(out["waited_s"], 9)

    def test_recovers_after_a_dropped_connection(self):
        self.start("fa")
        self.clock.at(5, self.fake.drop)
        self.clock.at(40, self.fake.restore)
        self.at(50, "fa", "done", GATE)
        out = self.watch(down_s=120)
        self.assertEqual(out["reason"], "gate")
        self.assertGreaterEqual(len(self.fake.calls_subscribed), 2)

    def test_server_down_too_long_is_a_crash(self):
        self.start("fa")
        self.clock.at(5, self.fake.drop)
        out = self.watch(down_s=60)
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", None, "unreachable"))
        self.assertGreaterEqual(out["waited_s"], 65)

    def test_a_named_agent_missing_at_start(self):
        out = self.watch(agents={"fz": None}, prefixes=())
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", "fz", "gone"))

    def test_an_agent_now_in_another_pane(self):
        self.start("fa")

        def respawn():
            self.fake.kill("fa")
            self.start("fa")
            self.fake.streams[-1].queue.clear()
        self.clock.at(5, respawn)
        out = self.watch()
        self.assertEqual((out["reason"], out["agent"]), ("crash", "fa"))

    def test_other_agents_are_ignored(self):
        self.start("fa")
        ws, pane = self.fake._new_ws("/r/other")
        self.fake.m_agent_start("manager", "claude", pane)
        self.clock.at(3, lambda: self.fake._set("manager", "blocked", SCREENS["permission"]))
        self.clock.at(4, lambda: self.fake.kill("manager"))
        out = self.watch(max_s=100)
        self.assertEqual(out["reason"], "limit")


class ZeroTokens(unittest.TestCase):
    FORBIDDEN = {"send", "steer", "stop", "control", "spawn", "close_pane", "remove_worktree",
                 "agent.prompt", "agent.send_keys", "agent.start", "pane.close", "pane.split",
                 "worktree.create", "worktree.remove", "_guard", "_start"}

    def names_in(self, path):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.alias):
                names.add(node.name.split(".")[-1])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
        return names

    def test_watcher_files_name_no_send_steer_stop_or_control_operation(self):
        for f in ("watch.py", "herdr_events.py"):
            with self.subTest(f=f):
                path = os.path.join(ROOT, "flowbook", "adapters", f)
                self.assertEqual(self.names_in(path) & self.FORBIDDEN, set())

    def test_watcher_imports_only_the_standard_library_and_the_adapter(self):
        for f in ("watch.py", "herdr_events.py"):
            with open(os.path.join(ROOT, "flowbook", "adapters", f), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertLessEqual(mods, {"argparse", "json", "re", "shlex", "signal", "socket", "sys",
                                        "time",
                                        "flowbook.adapters.guards", "flowbook.adapters.herdr",
                                        "flowbook.adapters.herdr_events"}, f)

    def test_line_budgets(self):
        for f in ("watch.py", "herdr.py"):
            with open(os.path.join(ROOT, "flowbook", "adapters", f), encoding="utf-8") as fh:
                self.assertLessEqual(len(fh.read().splitlines()), 400, f)


class CommandLine(unittest.TestCase):
    def setUp(self):
        """No test here may reach a real server, also when a bad argument is accepted by mistake."""
        none = os.path.join(tempfile.mkdtemp(), "none.sock")
        p = mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": none})
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = W.main(argv)
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        return code, json.loads(lines[0])

    def test_server_down_prints_one_crash_line(self):
        sock = os.path.join(tempfile.mkdtemp(), "none.sock")
        code, out = self.run_main(["--socket", sock, "--prefix", "f", "--down-s", "0.1"])
        self.assertEqual((code, out["reason"], out["state"]), (0, "crash", "unreachable"))

    def test_bad_arguments_print_one_error_line(self):
        for argv in (["--prefix", "f", "--idle-s", "0"], [], ["--nope"], ["--agent", "Bad Name"],
                     ["--prefix", "f", "--max-s", "inf"], ["--prefix", "f", "--seen", "fa"],
                     ["--prefix", "f", "--seen", "fa:x"],
                     ["--prefix", "f", "--seen", "fa:2"], ["--prefix", "f", "--seen", "fa:2:nope:w1:p1"],
                     ["--agent", "fa:"], ["--prefix", "f", "--since", "fa:2:then:w1:p1"]):
            with self.subTest(argv=argv):
                code, out = self.run_main(argv + ["--down-s", "0.1"])
                self.assertEqual((code, out["reason"]), (2, "error"))

    def test_a_server_that_trickles_its_reply_still_gives_one_line_in_time(self):
        """Each byte restarts the socket timeout, so only the alarm in main ends this run."""
        path = os.path.join(tempfile.mkdtemp(), "slow.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(1)
        srv.settimeout(5)
        done = threading.Event()

        def run():
            conn, _ = srv.accept()
            with conn:
                for _ in range(100):                             # at most 10 s
                    if done.wait(0.1):
                        return
                    try:
                        conn.sendall(b" ")
                    except OSError:
                        return
        th = threading.Thread(target=run, daemon=True)
        th.start()
        old, W.GRACE_S = W.GRACE_S, 0.3
        begin = time.monotonic()
        try:
            code, out = self.run_main(["--socket", path, "--agent", "fa:w1:p1", "--max-s", "0.5"])
        finally:
            W.GRACE_S = old
            done.set()
            th.join(5)
            srv.close()
        self.assertLess(time.monotonic() - begin, 3)
        self.assertEqual((code, out["reason"], out["next"]), (1, "limit", "--agent fa:w1:p1"))

    def test_the_default_limit_fits_a_foreground_call(self):
        a = W.parser().parse_args(["--prefix", "f"])
        self.assertLess(a.max_s + W.GRACE_S, 590)                # Claude Code stops it at 600 s

    def test_limit_exit_code(self):
        fake = FakeHerdr()
        w = W.Watcher(E.HerdrEvents(HerdrBackend(fake)), prefixes=("f",), max_s=0.01, poll_s=0.01)
        out = w.run()
        self.assertEqual((out["reason"], W.EXIT[out["reason"]]), ("limit", 1))
        self.assertEqual({W.EXIT[r] for r in W.WAKES}, {0})


class Stream(unittest.TestCase):
    """SocketStream against a tiny Unix socket server that speaks Herdr's stream form (T02)."""

    def serve(self, lines, reply=None, hold=False):
        path = os.path.join(tempfile.mkdtemp(), "s.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(1)
        srv.settimeout(5)
        got, release = {}, threading.Event()

        def run():
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                got["req"] = json.loads(conn.makefile("rb").readline())
                r = reply or {"id": got["req"]["id"], "result": {"type": "subscription_started"}}
                conn.sendall((json.dumps(r) + "\n").encode())
                for ln in lines:
                    conn.sendall((json.dumps(ln) + "\n").encode())
                if hold:
                    release.wait(5)
            srv.close()
        th = threading.Thread(target=run, daemon=True)
        th.start()
        self.addCleanup(th.join, 5)
        self.addCleanup(release.set)
        return path, got

    def test_events_then_end_of_stream(self):
        ev = {"event": "pane.agent_status_changed", "data": {"pane_id": "w1:p1", "agent_status": "idle"}}
        path, got = self.serve([ev])
        s = E.SocketStream(path, [{"type": "pane.agent_detected"}])
        self.assertEqual(s.next(5), ev)
        with self.assertRaises(Unreachable):
            s.next(5)
        s.close()
        self.assertEqual(got["req"]["method"], "events.subscribe")
        self.assertEqual(got["req"]["params"], {"subscriptions": [{"type": "pane.agent_detected"}]})

    def test_timeout_gives_none(self):
        path, _ = self.serve([], hold=True)
        s = E.SocketStream(path, [])
        self.assertIsNone(s.next(0.05))
        s.close()

    def test_error_reply(self):
        path, _ = self.serve([], reply={"id": "flowbook:events", "error": {"code": "bad", "message": "x"}})
        with self.assertRaises(HerdrError) as cm:
            E.SocketStream(path, [])
        self.assertEqual(cm.exception.code, "bad")

    def test_no_server(self):
        with self.assertRaises(Unreachable):
            E.SocketStream(os.path.join(tempfile.mkdtemp(), "none.sock"), [])

    def test_subscription_lists_the_global_type_and_each_pane(self):
        fake = FakeHerdr()
        E.HerdrEvents(HerdrBackend(fake)).subscribe({"w1:p2", "w1:p1"})
        self.assertEqual(fake.calls_subscribed[-1], [
            {"type": "pane.agent_detected"},
            {"type": "pane.agent_status_changed", "pane_id": "w1:p1"},
            {"type": "pane.agent_status_changed", "pane_id": "w1:p2"}])


if __name__ == "__main__":
    unittest.main()
