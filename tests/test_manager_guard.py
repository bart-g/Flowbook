"""T29: the manager turn-end guard.

It blocks a manager turn end while a task is `running` and no watcher process runs. It respects
`stop_hook_active` (no loop), skips sessions whose FLOWBOOK_ACTOR is not a manager, has an
off-switch the human types for one session, and fails open.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402
from flowbook.hooks import guard, settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
USAGE_RUN = os.path.join(os.path.dirname(HERE), "flowbook", "hooks", "usage_run.py")
SID = "11111111-0000-4000-8000-000000000029"
RUNNING = [{"task": "T1", "state": "running"}, {"task": "T2", "state": "gate"}]


def stop(active=False, session=SID):
    return {"session_id": session, "hook_event_name": "Stop", "stop_hook_active": active,
            "transcript_path": "/nonexistent", "cwd": "/p"}


class Judge(unittest.TestCase):
    def judge(self, event=None, env=None, tasks=RUNNING, watcher=False, off=False):
        return guard.judge(event or stop(), env if env is not None else {},
                           tasks=lambda: tasks, watcher=lambda: watcher, off=lambda s: off)

    def test_blocks_when_live_and_no_watcher(self):
        out = self.judge()
        self.assertEqual(out["decision"], "block")
        self.assertIn("T1", out["reason"])
        self.assertNotIn("T2", out["reason"])            # a gate waits for the human
        self.assertIn("docs/hooks.md", out["reason"])    # points to the switch for the human
        self.assertNotIn(guard.OFF_WORDS, out["reason"])  # but does not hand the model the phrase

    def test_allows_when_a_watcher_runs(self):
        self.assertIsNone(self.judge(watcher=True))

    def test_allows_when_nothing_is_running(self):
        for state in ("ready", "gate", "blocked", "shipped", "closed"):
            with self.subTest(state=state):
                self.assertIsNone(self.judge(tasks=[{"task": "T1", "state": state}]))

    def test_no_loop_second_try_ends(self):
        out = self.judge(event=stop(active=True))
        self.assertNotIn("decision", out)
        self.assertIn("T1", out["systemMessage"])

    def test_skips_worker_sessions(self):
        for actor in ("worker:fb-t1", "subagent:x", "garbage"):
            with self.subTest(actor=actor):
                self.assertIsNone(self.judge(env={"FLOWBOOK_ACTOR": actor}))

    def test_manager_actor_and_no_actor_are_guarded(self):
        for env in ({}, {"FLOWBOOK_ACTOR": "manager:fb-mgr"}):
            with self.subTest(env=env):
                self.assertEqual(self.judge(env=env)["decision"], "block")

    def test_off_switch(self):
        self.assertIsNone(self.judge(off=True))

    def test_fails_open(self):
        def boom():
            raise RuntimeError("records unreadable")
        for kw in ({"tasks": boom}, {"watcher": boom}):
            with self.subTest(kw=list(kw)):
                args = dict(tasks=lambda: RUNNING, watcher=lambda: False, off=lambda s: False)
                args.update(kw)
                out = guard.judge(stop(), {}, **args)
                self.assertNotIn("decision", out)
                self.assertIn("could not check", out["systemMessage"])
                self.assertNotIn("records unreadable", out["systemMessage"])   # no error text


class Watcher(unittest.TestCase):
    PS = """\
  501  100 /usr/bin/python3 -m flowbook.adapters.watch --prefix fb- --max-s 540
  501  101 python3 /x/flowbook/adapters/watch.py --prefix fb-
  501  102 vim flowbook.adapters.watch
  501  103 grep flowbook.adapters.watch
    0  104 /usr/bin/python3 -m flowbook.adapters.watch --prefix fb-
  501  105 /bin/zsh -c python3 -m flowbook.adapters.watch --prefix fb-
"""

    def test_finds_own_users_watcher(self):
        self.assertEqual(guard.watchers(self.PS, uid=501, own_pid=999), [100, 101])

    def test_other_user_and_look_alikes_do_not_count(self):
        self.assertEqual(guard.watchers(self.PS.replace("  501  100", "  777  100")
                                        .replace("  501  101", "  777  101"),
                                        uid=501, own_pid=999), [])

    def test_other_spellings_count(self):
        ps = ("  501  200 /usr/bin/python3 -Im flowbook.adapters.watch --prefix fb-\n"
              "  501  201 python3 -mflowbook.adapters.watch\n"
              "  501  202 /x/bin/python3.11 -I -S -m flowbook.adapters.watch\n"
              "  501  203 python3 --m flowbook.adapters.watch\n")
        self.assertEqual(guard.watchers(ps, uid=501, own_pid=1), [200, 201, 202])

    def test_prefix_scopes_to_this_project(self):
        ps = ("  501  300 python3 -m flowbook.adapters.watch --prefix other- --max-s 540\n"
              "  501  301 python3 -m flowbook.adapters.watch --prefix fb- --agent fb-t1\n"
              "  501  302 python3 -m flowbook.adapters.watch --prefix=fb-\n"
              "  501  303 python3 -m flowbook.adapters.watch --agent fb-t2:w1:p1\n"
              "  501  304 python3 -m flowbook.adapters.watch --seen fb-t3:12:gate:w1:p1\n"
              "  501  305 python3 -m flowbook.adapters.watch --prefix fb-x --agent other-t1\n"
              "  501  306 python3 -m flowbook.adapters.watch --prefix fb\n"
              "  501  307 python3 -m flowbook.adapters.watch\n")
        self.assertEqual(guard.watchers(ps, uid=501, own_pid=1, prefix="fb-"),
                         [301, 302, 303, 304])
        self.assertEqual(guard.watchers(ps, uid=501, own_pid=1),          # no prefix: any watcher
                         [300, 301, 302, 303, 304, 305, 306, 307])

    def test_ps_runs(self):
        self.assertIsInstance(guard.watcher_running(), bool)   # real ps, read only


class OffSwitch(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.records = os.path.join(os.path.realpath(t.name), "records")
        os.makedirs(self.records)

    def prompt(self, text, session=SID, env=None):
        out = io.StringIO()
        guard.main(["manager-prompt", "--project", "/p", "--records", self.records],
                   stdin=io.StringIO(json.dumps({"session_id": session, "prompt": text,
                                                 "hook_event_name": "UserPromptSubmit"})),
                   stdout=out, env=env or {})
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_phrase_is_not_a_command(self):
        # N9: the phrase must not read as a `flowbook` CLI verb.
        for words in (guard.OFF_WORDS, guard.ON_WORDS):
            self.assertFalse(words.split()[0] in ("flowbook", "/flowbook"), words)
            self.assertFalse(words.startswith("/") or words.startswith("!"), words)
        self.assertEqual(guard.OFF_WORDS, "guard off for this session")
        self.assertEqual(guard.ON_WORDS, "guard on for this session")
        self.assertIsNone(self.prompt("flowbook guard off"))   # the old phrase does nothing
        self.assertFalse(guard.is_off(self.records, SID))

    def test_off_then_on(self):
        out = self.prompt("  Guard OFF for this   session \n")
        self.assertEqual(out["decision"], "block")           # no model turn is spent
        self.assertIn("off", out["reason"])
        self.assertTrue(guard.is_off(self.records, SID))
        self.assertFalse(guard.is_off(self.records, "another-session"))   # one session only
        self.prompt(guard.ON_WORDS)
        self.assertFalse(guard.is_off(self.records, SID))

    def test_other_prompts_pass_untouched(self):
        for text in ("please guard off for this session", "guard off for this session.", "hello",
                     "guard off for this session\nand also do X", ""):
            with self.subTest(text=text):
                self.assertIsNone(self.prompt(text))
        self.assertFalse(guard.is_off(self.records, SID))

    def test_worker_cannot_use_it(self):
        self.assertIsNone(self.prompt(guard.OFF_WORDS, env={"FLOWBOOK_ACTOR": "worker:fb-1"}))
        self.assertFalse(guard.is_off(self.records, SID))

    def test_records_folder_is_never_created(self):
        os.rmdir(self.records)
        out = self.prompt(guard.OFF_WORDS)
        self.assertIn("still on", out["reason"])
        self.assertFalse(os.path.exists(self.records))

    def test_odd_session_id_is_refused(self):
        self.prompt(guard.OFF_WORDS, session="../../x")
        self.assertFalse(os.path.exists(os.path.join(self.records, "x")))
        self.assertFalse(guard.is_off(self.records, "../../x"))


class LiveTasks(unittest.TestCase):
    """The guard reads task states from the folded records, read only."""

    def test_running_task_is_live(self):
        with h.TempProject() as p:
            m = h.ctx(p.root, p.cfg, h.MANAGER)
            h.new_task(m, "T1", p.repos, worker="fb-a")
            self.assertEqual(guard.live_tasks(p.root, cfg=p.cfg), [])
            ops.stage_start(h.ctx(p.root, p.cfg, {"kind": "worker", "id": "fb-a"}), "T1")
            self.assertEqual(guard.live_tasks(p.root, cfg=p.cfg), ["T1"])
            from flowbook import records as R
            real = R.settings(p.cfg, p.root).path
            link = os.path.join(os.path.dirname(p.root), "records-link")
            os.symlink(real, link)                       # the same folder by another path
            self.assertEqual(guard.live_tasks(p.root, cfg=p.cfg, records=link), ["T1"])
            with self.assertRaises(ValueError):
                guard.live_tasks(p.root, cfg=p.cfg, records=os.path.dirname(p.root))


class Program(unittest.TestCase):
    """The real launcher: fails open, never blocks on its own error."""

    def run_prog(self, *args, stdin, env=None):
        e = {k: v for k, v in os.environ.items() if k != "FLOWBOOK_ACTOR"}
        e.update(env or {})
        return subprocess.run([sys.executable, "-I", "-S", "-B", USAGE_RUN, *args], input=stdin,
                              capture_output=True, text=True, timeout=60, env=e)

    def test_bad_input_and_missing_project_allow(self):
        for stdin in ("{bad", json.dumps(stop())):
            with self.subTest(stdin=stdin):
                p = self.run_prog("manager-stop", "--project", "/nonexistent/p", stdin=stdin)
                self.assertEqual(p.returncode, 0)
                self.assertNotIn('"block"', p.stdout)

    def test_skips_worker(self):
        p = self.run_prog("manager-stop", "--project", "/nonexistent/p", stdin=json.dumps(stop()),
                          env={"FLOWBOOK_ACTOR": "worker:fb-1"})
        self.assertEqual((p.returncode, p.stdout), (0, ""))


    def test_options_carry_the_prefix(self):
        self.assertEqual(guard._opts(["--project", "/p", "--records", "/r", "--prefix", "fb-"]),
                         ("/p", "/r", "fb-"))
        self.assertEqual(guard._opts(["--project", "/p"]), ("/p", "/p/.flowbook/records", None))
        for bad in ("", "a b", "-x", "../x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                guard._opts(["--project", "/p", "--prefix", bad])


class ManagerSettings(unittest.TestCase):
    def test_shape(self):
        s = settings.manager_settings(project="/p/home", python="/usr/bin/python3",
                                      records="/p/home/.flowbook/records")
        self.assertEqual(set(s), {"hooks"})
        self.assertEqual(set(s["hooks"]), {"Stop", "UserPromptSubmit"})
        tail = "--project /p/home --records /p/home/.flowbook/records"
        (st,) = s["hooks"]["Stop"][0]["hooks"]
        (pr,) = s["hooks"]["UserPromptSubmit"][0]["hooks"]
        self.assertEqual(st["command"], f"/usr/bin/python3 -I -S -B {settings.USAGE_RUN_PY} "
                                        f"manager-stop {tail}")
        self.assertEqual(pr["command"], f"/usr/bin/python3 -I -S -B {settings.USAGE_RUN_PY} "
                                        f"manager-prompt {tail}")

    def test_prefix_is_passed_on(self):
        s = settings.manager_settings(project="/p/home", python="/usr/bin/python3",
                                      records="/p/home/.flowbook/records", prefix="fb-")
        for key in ("Stop", "UserPromptSubmit"):
            self.assertTrue(s["hooks"][key][0]["hooks"][0]["command"].endswith(" --prefix fb-"))
        with self.assertRaises(ValueError):
            settings.manager_settings(project="/p/home", records="/r", prefix="fb-; rm -rf /")

    def module(self, *args):
        return subprocess.run([sys.executable, "-m", "flowbook.hooks.settings", *args],
                              capture_output=True, text=True, timeout=60,
                              cwd=os.path.dirname(HERE))

    def test_printed_by_module(self):
        with tempfile.TemporaryDirectory() as t:
            home = os.path.realpath(t)
            rec = os.path.join(home, ".flowbook", "records")
            r = self.module("manager", "--project", home, "--records", rec, "--prefix", "fb-")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout), settings.manager_settings(
                project=home, records=rec, prefix="fb-"))

    def test_bad_input_is_one_line_and_nonzero(self):
        # N8: inside `claude --settings "$(...)"` a traceback would become empty settings.
        with tempfile.TemporaryDirectory() as t:
            home = os.path.realpath(t)
            afile = os.path.join(home, "f")
            open(afile, "w").close()
            cases = {
                "missing project": ("manager", "--project", "/nonexistent/flowbook-p"),
                "project is a file": ("manager", "--project", afile),
                "no config": ("manager", "--project", home),
                "no --project": ("manager",),
                "unknown who": ("worker", "--project", home),
                "unknown flag": ("manager", "--project", home, "--bogus"),
                "no arguments": (),
                "bad prefix": ("manager", "--project", home, "--records", home,
                               "--prefix", "a b"),
            }
            for name, args in cases.items():
                with self.subTest(name):
                    r = self.module(*args)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertEqual(r.stdout, "")
                    lines = r.stderr.splitlines()
                    self.assertEqual(len(lines), 1, r.stderr)
                    self.assertTrue(lines[0].startswith("flowbook.hooks.settings: "), lines[0])
                    self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
