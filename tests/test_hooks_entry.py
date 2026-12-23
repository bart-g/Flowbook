"""T16: the hook programs end to end, as Claude Code runs them: JSON on stdin, the answer on
stdout. Recorded inputs from a real session are in tests/fixtures/hooks/. Also the per-worker
settings (AC5) and the rule list (a slot for H2)."""

import glob
import json
import os
import unittest

from flowbook.hooks import entry, settings, stop_status
from hooks_fixture import DEFAULT_AUTHORITY as AUTH, FIXTURES, RUN_PY, HookBase, pre, run_hook
from t05_fixtures import FixtureCase


class Program(HookBase):
    def test_deny_answer_shape(self):
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git commit -m x"}, self.root),
                     "--project", self.root)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("commit", hso["permissionDecisionReason"])

    def test_allow_prints_nothing(self):
        """Never "allow": that would skip Claude Code's own permission prompt."""
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git status"}, self.root),
                     "--project", self.root)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_bad_input_fails_closed(self):
        import subprocess
        import sys
        p = subprocess.run([sys.executable, "-I", "-B", RUN_PY, "pre-tool-use"], input="{not json",
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_rule_error_fails_closed(self):
        def boom(call, ctx):
            raise ValueError("bug")
        rules = [("boom", boom)]
        r = entry.judge(pre("Bash", {"command": "ls"}, self.root), self.ctx, rules=rules)
        self.assertIn("error", r)

    def test_stop_program(self):
        ev = {"session_id": "s", "transcript_path": "/x", "cwd": self.root,
              "hook_event_name": "Stop", "stop_hook_active": False,
              "last_assistant_message": "done"}
        p = run_hook("stop", ev)
        self.assertEqual(json.loads(p.stdout)["decision"], "block")
        ev["last_assistant_message"] = "STATUS: Done"
        self.assertEqual(run_hook("stop", ev).stdout, "")

    def test_runs_without_flowbook_on_the_path(self):
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git push"}, self.root),
                     "--project", self.root, env={"PYTHONPATH": "/nonexistent"})
        self.assertIn("deny", p.stdout)


class Recorded(HookBase):
    """Inputs recorded from Claude Code 2.1.351 (EV/live-session.md), paths rewritten to this
    temp repo. Each file holds {"input": ..., "deny": true|false, "state": <task state>}."""

    def test_recorded_inputs(self):
        files = sorted(glob.glob(os.path.join(FIXTURES, "*.json")))
        self.assertEqual(len(files), 9, "recorded inputs missing")
        os.makedirs(os.path.join(self.root, "scratch"))
        with open(os.path.join(self.root, "scratch", "notes.md"), "w") as f:
            f.write("notes\n")
        for path in files:
            with open(path) as f:
                case = json.load(f)
            ev = json.loads(json.dumps(case["input"]).replace("@ROOT@", self.root))
            self.STATE = case.get("state", "running")
            with self.subTest(path=os.path.basename(path)):
                if ev["hook_event_name"] == "Stop":
                    out = stop_status.judge(ev)
                    self.assertEqual((out or {}).get("decision") == "block", case["deny"], out)
                else:
                    r = entry.judge(ev, self.make_ctx())
                    self.assertEqual(r is not None, case["deny"], r)


class RuleList(unittest.TestCase):
    def test_order_and_h2_slot(self):
        names = [n for n, _ in entry.PRE_TOOL_RULES]
        self.assertEqual(names, ["human", "paths", "git", "post", "inline", "gatelock",
                                 "paid_build"])        # H2 last: it uses up an approval


class WorkerSettings(FixtureCase):
    """The builder always reads the project config (PBK), so the project is a real one."""

    def test_shape(self):
        s = settings.worker_settings(task="T7", project=str(self.project), worktrees=["/w/t7"],
                                     python="/usr/bin/python3", authority=AUTH,
                                     records="/p/home/.flowbook/records",
                                     paid_builds=["make deploy*"], settings_file="/s/T7.json")
        self.assertEqual(set(s), {"hooks", "statusLine"})      # T29 adds the status line
        pre_ = s["hooks"]["PreToolUse"]
        self.assertEqual(pre_[0]["matcher"], "*")
        cmd = pre_[0]["hooks"][0]["command"]
        self.assertIn(RUN_PY, cmd)
        for part in ("/usr/bin/python3 -I -S -B", "pre-tool-use", "--task T7",
                     f"--project {self.project}", "--worktree /w/t7", "--authority commit=human",
                     "--records /p/home/.flowbook/records", "--paid-build 'make deploy*'",
                     "--settings-file /s/T7.json"):
            self.assertIn(part, cmd)
        stop = s["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn(" stop", stop)

    def test_quotes_paths(self):
        project = self.project.rename(self.project.with_name("my home"))
        s = settings.worker_settings(task="T7", project=str(project), worktrees=["/w/a b"],
                                     authority=AUTH, records="/p/my home/r")
        self.assertIn(f"'{project}'", s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])

    def test_json_text(self):
        text = settings.worker_settings_json(task="T7", project=str(self.project), worktrees=["/w"],
                                             authority=AUTH, records="/p/r")
        self.assertEqual(json.loads(text)["hooks"]["Stop"][0]["hooks"][0]["type"], "command")


if __name__ == "__main__":
    unittest.main()
