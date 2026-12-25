"""T14: the Herdr adapter against a live Herdr, in its own named scratch session only.

Skipped unless HERDR_ENV is set and FLOWBOOK_LIVE_HERDR=1 (an explicit opt-in: Herdr sets HERDR_ENV
in every pane). The Claude cases also need FLOWBOOK_LIVE_CLAUDE=1, because they spend model quota. Each class starts its own server `fbt14-<random>` with a clean environment,
works only in scratch repos it creates under a fresh temp folder, and stops and deletes its session
at the end. It never calls the default session. FLOWBOOK_LIVE_RECORD=<file> keeps a JSON record.
"""

import glob
import json
import os
import secrets
import signal
import subprocess
import tempfile
import time
import unittest
import uuid

from flowbook.adapters import herdr as H
from flowbook.hooks import settings

import adapter_fixture as F

LIVE = bool(os.environ.get("HERDR_ENV")) and os.environ.get("FLOWBOOK_LIVE_HERDR") == "1"
CLAUDE = LIVE and os.environ.get("FLOWBOOK_LIVE_CLAUDE") == "1"
PREFIX = "fbt14-"
CLEAN_ENV = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG") if k in os.environ}
CLEAN_ENV.update(TERM="xterm-256color", SHELL="/bin/zsh")


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          timeout=60).stdout


class Lab(unittest.TestCase):
    """A named scratch Herdr server plus a scratch repo. Never the default session."""

    record = []

    @classmethod
    def setUpClass(cls):
        cls.session = PREFIX + secrets.token_hex(3)
        assert cls.session != "default"
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix=PREFIX))
        cls.sock = H.socket_path(cls.session)
        cls.start_server()
        try:
            cls.setup_lab()
        except BaseException:
            cls.stop_server()                  # a failed setup must not leave its server running
            raise

    @classmethod
    def setup_lab(cls):
        cls.t = H.SocketTransport(cls.sock)
        cls.b = H.HerdrBackend(cls.t)
        cls.repo = os.path.join(cls.root, "repo")
        os.makedirs(cls.repo)
        git("init", "-q", "-b", "main", cwd=cls.repo)
        with open(os.path.join(cls.repo, ".gitignore"), "w") as f:
            f.write(".flowbook/staging/\n.flowbook/records/\n")
        # spawn needs hook settings (HSI S1), read from a Flowbook config (S2): a minimal one,
        # and the records folder the settings file goes in (`flowbook init` makes it; R2-N2)
        os.makedirs(os.path.join(cls.repo, ".flowbook", "records"))
        for name, text in (("config.toml", F.CONFIG), ("work.md", "work\n")):
            os.makedirs(os.path.join(cls.repo, ".flowbook"), exist_ok=True)
            with open(os.path.join(cls.repo, ".flowbook", name), "w") as f:
                f.write(text)
        git("add", ".gitignore", ".flowbook", cwd=cls.repo)
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init",
            cwd=cls.repo)
        ws = cls.t.call("workspace.create", {"cwd": cls.repo, "label": PREFIX + "main", "focus": False})
        cls.ws = ws["workspace"]["workspace_id"]

    @classmethod
    def start_server(cls):
        with open(os.path.join(cls.root, "server.log"), "a") as log:
            cls.server = subprocess.Popen(["herdr", "--session", cls.session, "server"],
                                          env=CLEAN_ENV, stdout=log, stderr=subprocess.STDOUT,
                                          start_new_session=True)
        for _ in range(60):
            try:
                H.SocketTransport(cls.sock, timeout_s=2).call("ping")
                return
            except H.HerdrError:
                time.sleep(0.25)
        cls.stop_server()                      # its own server only, by name and by its handle
        raise RuntimeError("scratch Herdr server did not start")

    @classmethod
    def herdr_session(cls, verb):
        subprocess.run(["herdr", "session", verb, cls.session, "--json"], env=CLEAN_ENV,
                       capture_output=True, text=True, timeout=30)

    @classmethod
    def stop_server(cls):
        """Stop and delete this class's own session; kill only the server process it started."""
        cls.herdr_session("stop")
        try:
            cls.server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait(timeout=10)
        cls.herdr_session("delete")

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()
        out = os.environ.get("FLOWBOOK_LIVE_RECORD")
        if out:
            with open(out, "a") as f:
                for row in cls.record:
                    f.write(json.dumps(row) + "\n")

    @classmethod
    def hooks(cls, path, task="T14"):
        """spawn keywords: the task, Flowbook's hook settings for a worker at `path`, and the repo
        (needed when the worktree does not exist yet; HSI R2-N5)."""
        return {"task": task, "hook_settings": settings.worker_settings_json(task, cls.repo, [path]),
                "repo": cls.repo}

    def rec(self, case, **data):
        self.record.append({"case": case, "session": self.session, **data})


@unittest.skipUnless(LIVE, "live Herdr tests need HERDR_ENV and FLOWBOOK_LIVE_HERDR=1")
class LiveNoModel(Lab):
    def test_check_protocol(self):
        info = self.b.check()
        self.rec("check", **info)
        self.assertGreaterEqual(info["protocol"], 22)

    def test_dirty_worktree_refused_then_clean_removed_branch_kept(self):
        path = os.path.join(self.root, "wt", "dirty")
        r = self.t.call("worktree.create", {"workspace_id": self.ws, "branch": PREFIX + "dirty",
                                            "base": "main", "path": path, "label": PREFIX + "dirty",
                                            "focus": False})
        ws = r["workspace"]["workspace_id"]
        open(os.path.join(path, "untracked.txt"), "w").close()
        with self.assertRaises(H.Refused) as cm:
            self.b.remove_worktree(ws)
        self.assertEqual(cm.exception.code, "dirty_worktree")
        self.assertTrue(os.path.isdir(path))
        os.remove(os.path.join(path, "untracked.txt"))
        self.b.remove_worktree(ws)
        self.assertFalse(os.path.exists(path))
        branches = git("branch", "--list", PREFIX + "dirty", cwd=self.repo)
        self.rec("worktree_remove", refused=str(cm.exception), branch_after=branches.strip())
        self.assertIn(PREFIX + "dirty", branches)

    def test_socket_drop_and_reconnect(self):
        self.herdr_session("stop")
        self.server.wait(timeout=30)
        with self.assertRaises(H.Unreachable):
            self.b.status("nobody")
        type(self).start_server()
        info = self.b.check()
        snap = self.t.call("session.snapshot")
        self.rec("socket_drop", after_restart=info, snapshot_keys=sorted(snap)[:10])
        self.assertEqual(self.b.status("nobody")["state"], "gone")


@unittest.skipUnless(CLAUDE, "live Claude cases need HERDR_ENV, FLOWBOOK_LIVE_HERDR=1 and "
                             "FLOWBOOK_LIVE_CLAUDE=1")
class LiveClaude(Lab):
    """Ordered steps; each test relies on the ones before it. Model: haiku, tiny prompts."""

    @classmethod
    def setup_lab(cls):
        super().setup_lab()
        r = cls.root
        with open(os.path.join(r, "hang.sh"), "w") as f:
            f.write("sleep 120\necho HANG_DONE\n")
        with open(os.path.join(r, "die.sh"), "w") as f:     # kills only its own test agent
            f.write('[ "$FLOWBOOK_ACTOR" = "worker:fb" ] || exit 3\npid=$$\n'
                    'while [ "$pid" -gt 1 ]; do\n  case "$(ps -o args= -p "$pid")" in\n'
                    '    claude\\ *|*/claude\\ *) kill -9 "$pid"; exit 0;;\n  esac\n'
                    '  pid=$(ps -o ppid= -p "$pid" | tr -d " ")\ndone\nexit 4\n')
        with open(os.path.join(r, "big.txt"), "w") as f:
            for i in range(1500):
                f.write(f"Line {i}: the quick brown fox jumps over the lazy dog, item {i * 7}.\n")
        allow = [f"Bash(bash {r}/hang.sh)", f"Bash(bash {r}/die.sh)", f"Read(/{r}/**)"]
        # The adapter takes no free-form settings (M2-10), so the lab's settings are project
        # settings committed in its own scratch repo: main for every worker, and a branch with a
        # small compaction window for test_09.
        cls.commit_settings("main", {"permissions": {"allow": allow}})
        cls.commit_settings(PREFIX + "compact", {
            "permissions": {"allow": allow}, "autoCompactWindow": 60000,
            "env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "60000"}})
        cls.ids = {}

    @classmethod
    def commit_settings(cls, branch, settings):
        if branch != "main":
            git("checkout", "-q", "-b", branch, "main", cwd=cls.repo)
        os.makedirs(os.path.join(cls.repo, ".claude"), exist_ok=True)
        with open(os.path.join(cls.repo, ".claude", "settings.json"), "w") as f:
            json.dump(settings, f)
        git("add", ".claude/settings.json", cwd=cls.repo)
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m",
            "lab settings", cwd=cls.repo)
        git("checkout", "-q", "main", cwd=cls.repo)

    def args(self, name):
        self.ids[name] = str(uuid.uuid4())
        return ["--permission-mode", "default", "--session-id", self.ids[name]]

    def screen(self, name):
        return self.b.read(name)["text"]

    def claude_pid(self, pane):
        info = self.t.call("pane.process_info", {"pane_id": pane})["process_info"]
        return next(p["pid"] for p in info["foreground_processes"] if p["argv0"] == "claude")

    def test_01_trust_dialog_refused_then_fixture_accepts(self):
        path = os.path.join(self.root, "wt", "a")
        with self.assertRaises(H.Refused) as cm:
            self.b.spawn("fa", repo_workspace=self.ws, branch=PREFIX + "a", base="main", path=path,
                         model="haiku", actor="worker:fa", args=self.args("fa"), **self.hooks(path))
        self.assertEqual(cm.exception.code, "trust_dialog")
        shown = self.screen("fa")
        self.assertEqual(H.classify_screen(shown), "trust")
        # Q3 (Bart): the test fixture, not the adapter, accepts it once for its own scratch repo.
        self.t.call("agent.send_keys", {"target": "fa", "keys": ["down", "enter"]})
        r = self.b.wait("fa", ["idle", "done"], timeout_s=60)
        self.rec("trust", refused=str(cm.exception), state_after_fixture=r["state"],
                 path=self.b.status("fa")["path"])
        self.assertEqual(self.b.status("fa")["path"], path)
        self.assertEqual(r["state"], "idle")
        type(self).a = self.b.status("fa")

    def test_02_env_and_model_reach_the_agent(self):
        pid = self.claude_pid(self.a["pane"])
        ps = subprocess.run(["ps", "eww", "-o", "command=", "-p", str(pid)], capture_output=True,
                            text=True, timeout=10).stdout
        self.rec("env_model", actor="FLOWBOOK_ACTOR=worker:fa" in ps, agent="FLOWBOOK_AGENT=1" in ps,
                 model="--model haiku" in ps)
        self.assertIn("FLOWBOOK_ACTOR=worker:fa", ps)
        self.assertIn("FLOWBOOK_AGENT=1", ps)
        self.assertIn("--model haiku", ps)

    def test_03_prompt_and_read(self):
        r = self.b.send("fa", "Reply with the single word PONG and nothing else.", timeout_s=120)
        self.rec("prompt", state=r["state"])
        self.assertIn(r["state"], ("idle", "done"))
        self.assertIn("PONG", self.screen("fa"))

    def test_04_prompt_refused_while_a_dialog_shows(self):
        ask = "Use the Bash tool to run exactly: touch probe.txt . Nothing else."
        for _ in range(2):
            r = self.b.send("fa", ask, timeout_s=120)
            if r["state"] == "agent_waiting_input":
                break
        self.assertEqual(r["state"], "agent_waiting_input")
        before = self.screen("fa")
        with self.assertRaises(H.Refused) as cm:
            self.b.send("fa", "SECOND_PROMPT_MARKER")
        after = self.screen("fa")
        self.assertNotIn("SECOND_PROMPT_MARKER", after)
        self.assertFalse(os.path.exists(os.path.join(self.root, "wt", "a", "probe.txt")))
        self.b.control("fa", "escape")
        r2 = self.b.wait("fa", ["idle", "done"], timeout_s=30)
        self.rec("dialog_refusal", dialog=H.classify_screen(before), refused=cm.exception.code,
                 state_after_escape=r2["state"])
        self.assertIn(r2["state"], ("idle", "done"))

    def test_05_steer_inbox_and_doorbell(self):
        r = self.b.steer("fa", "USER: reply with the single word STEERED and nothing else.",
                         os.path.join(self.root, "wt", "a"), "T14", timeout_s=120)
        self.assertTrue(r["rung"], r)
        self.b.wait("fa", ["idle", "done"], timeout_s=120)
        text = self.screen("fa")
        self.rec("steer", n=r["n"], rung=r["rung"], answered="STEERED" in text)
        self.assertTrue(os.path.exists(r["path"]))
        self.assertIn("STEERED", text)

    def test_06_ctrl_c_on_a_hung_agent(self):
        r = self.b.send("fa", f"Use the Bash tool to run exactly: bash {self.root}/hang.sh", timeout_s=20)
        self.assertTrue(r.get("timed_out"), r)
        self.assertEqual(r["state"], "working")
        q = self.b.steer("fa", "USER: not now", os.path.join(self.root, "wt", "a"), "T14")
        with self.assertRaises(H.Refused) as busy:
            self.b.stop("fa")
        self.assertEqual((q["rung"], q["queued"], busy.exception.code), (False, True, "busy"))
        self.assertNotIn("not now", self.screen("fa"))
        t0 = time.monotonic()
        self.b.control("fa", "ctrl+c")
        r2 = self.b.wait("fa", ["idle", "done"], timeout_s=30)
        self.rec("ctrl_c", state_before=r["state"], state_after=r2["state"], steer_while_working=q,
                 seconds=round(time.monotonic() - t0, 1), screen_tail=self.screen("fa").splitlines()[-6:])
        self.assertIn(r2["state"], ("idle", "done"))

    def test_07_stop(self):
        r = self.b.stop("fa")
        self.rec("stop", **r)
        self.assertEqual(self.b.status("fa")["state"], "gone")
        with self.assertRaises(H.HerdrError):
            self.t.call("pane.read", {"pane_id": self.a["pane"], "source": "visible"})

    def test_08_claude_dies_mid_turn_and_its_pane_is_not_reused(self):
        ws = self.a["workspace"]
        path = self.a["path"]
        fb = self.b.spawn("fb", workspace=ws, model="haiku", actor="worker:fb", args=self.args("fb"),
                          path=path, **self.hooks(path))
        r = self.b.send("fb", f"Use the Bash tool to run exactly: bash {self.root}/die.sh", timeout_s=60)
        status_right_after = self.b.status("fb")["state"]
        dead = self.t.call("pane.read", {"pane_id": fb["pane"], "source": "visible", "lines": 8})
        left = dead.get("read", dead)["text"]
        again = self.b.spawn("fb", workspace=ws, model="haiku", actor="worker:fb", args=self.args("fb2"),
                             path=path, **self.hooks(path))
        self.assertNotEqual(again["pane"], fb["pane"])
        d = self.b.send("fb", "Use the Bash tool to run exactly: touch probe2.txt . Nothing else.",
                        timeout_s=120)
        if d["state"] != "agent_waiting_input":
            d = self.b.send("fb", "Use the Bash tool to run exactly: touch probe2.txt . Nothing else.",
                            timeout_s=120)
        self.rec("dies_mid_turn", send_result=r["state"], status_right_after=status_right_after,
                 old_pane=fb["pane"], new_pane=again["pane"], old_screen_tail=left.splitlines()[-4:],
                 dialog_in_new_pane=d["state"])
        self.assertEqual(r["state"], "gone")
        self.assertEqual(d["state"], "agent_waiting_input")
        self.b.control("fb", "escape")
        self.b.wait("fb", ["idle", "done"], timeout_s=30)
        self.b.stop("fb")
        self.assertEqual(self.b.close_pane(fb)["closed"], True)  # the dead pane: closed, never reused

    def test_09_auto_compaction(self):
        path = os.path.join(self.root, "wt", "c")
        fc = self.b.spawn("fc", repo_workspace=self.ws, branch=PREFIX + "c", base=PREFIX + "compact",
                          path=path, model="haiku", actor="worker:fc", args=self.args("fc"),
                          **self.hooks(path))
        type(self).c = fc
        states = []
        for i in range(3):
            r = self.b.send("fc", f"Use the Read tool to read {self.root}/big.txt in full, then reply "
                                  f"with the single word READ{i}.", timeout_s=240)
            states.append(r["state"])
        logs = glob.glob(os.path.expanduser(f"~/.claude/projects/*/{self.ids['fc']}.jsonl"))
        compacts = []
        if logs:
            with open(logs[0]) as f:
                rows = [json.loads(line) for line in f]
            compacts = [r.get("compactMetadata", {}) for r in rows
                        if r.get("subtype") == "compact_boundary"]
        self.rec("auto_compaction", turn_states=states, compactions=compacts,
                 status=self.b.status("fc")["state"])
        self.assertTrue(any(c.get("trigger") == "auto" for c in compacts), compacts)
        self.assertIn(self.b.status("fc")["state"], ("idle", "done"))

    def test_10_live_agent_across_a_server_restart(self):
        pid = self.claude_pid(self.c["pane"])
        r = self.b.send("fc", f"Use the Bash tool to run exactly: bash {self.root}/hang.sh", timeout_s=10)
        self.herdr_session("stop")
        self.server.wait(timeout=30)
        time.sleep(2)
        alive_after_stop = _alive(pid)
        type(self).start_server()
        agents = self.t.call("agent.list")["agents"]
        alive_after_restart = _alive(pid)
        panes = self.t.call("session.snapshot")
        self.rec("server_restart", state_before=r["state"], pid_alive_after_stop=alive_after_stop,
                 pid_alive_after_restart=alive_after_restart, agents_after=[a.get("name") for a in agents],
                 snapshot_keys=sorted(panes)[:10])
        if alive_after_restart:        # our own test agent only: its env says so
            ps = subprocess.run(["ps", "eww", "-o", "command=", "-p", str(pid)], capture_output=True,
                                text=True, timeout=10).stdout
            if "FLOWBOOK_ACTOR=worker:fc" in ps:
                os.kill(pid, signal.SIGTERM)
        self.assertEqual(self.b.status("fc")["state"], "gone")


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    unittest.main()
