"""T29: usage and lifecycle hooks write the usage side file (spec §2.4, G1 decisions 8 and 9).

Recorded hook inputs from a real Claude Code session are in tests/fixtures/usage/ (from the T02
spike, paths masked). No live session is needed. The usage hooks fail open and silent.
"""

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from flowbook.hooks import entry, settings, usage  # noqa: E402
from t05_fixtures import FixtureCase  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "usage")
USAGE_RUN = os.path.join(os.path.dirname(HERE), "flowbook", "hooks", "usage_run.py")
S1 = "0a000000-0000-4000-8000-000000000003"       # startup, then compaction (same id)
S2 = "2e9b5add-768d-4a85-9437-b7ca94157ce9"       # after /clear (a new id)


def fixture(name, **over):
    with open(os.path.join(FIX, name)) as f:
        d = json.load(f)
    d.update(over)
    return d


def transcript(path, peaks=(), compactions=0):
    """A session log: one assistant entry per context size, then compaction lines."""
    with open(path, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"content": "secret prompt"}}) + "\n")
        for n in peaks:
            f.write(json.dumps({"type": "assistant", "message": {"usage": {
                "input_tokens": 2, "cache_read_input_tokens": n - 102,
                "cache_creation_input_tokens": 100, "output_tokens": 9}}}) + "\n")
        for _ in range(compactions):
            f.write(json.dumps({"type": "system", "subtype": "compact_boundary",
                                "compactMetadata": {"trigger": "auto", "preTokens": 9}}) + "\n")
    return path


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = os.path.realpath(t.name)
        self.records = os.path.join(self.tmp, "records")
        os.makedirs(self.records)
        self.env = {"FLOWBOOK_ACTOR": "worker:fb-t1"}

    def hook(self, event, payload, task="T1"):
        out = io.StringIO()
        code = usage.main([event, "--task", task, "--records", self.records],
                          stdin=io.StringIO(json.dumps(payload)), stdout=out, env=self.env)
        self.assertEqual(code, 0)
        return out.getvalue()

    def lines(self, task="T1"):
        return usage.read(self.records, task)


class SideFile(Base):
    def test_path_format_and_mode(self):
        self.hook("session-start", fixture("sessionstart-startup.json"))
        path = os.path.join(self.records, "usage", "T1.jsonl")
        self.assertEqual(usage.side_path(self.records, "T1"), path)
        with open(path) as f:
            raw = f.read()
        self.assertTrue(raw.endswith("\n"))
        rec = json.loads(raw)
        self.assertRegex(rec["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual((rec["task"], rec["session"], rec["kind"], rec["source"]),
                         ("T1", S1, "session", "startup"))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_no_text_from_prompt_or_output(self):
        self.hook("prompt", {"session_id": S1, "hook_event_name": "UserPromptSubmit",
                             "prompt": "my secret plan", "cwd": "/w"})
        self.hook("stop-failure", {"session_id": S1, "hook_event_name": "StopFailure",
                                   "error": "rate_limit", "error_details": "secret detail",
                                   "last_assistant_message": "secret answer"})
        raw = open(usage.side_path(self.records, "T1")).read()
        self.assertNotIn("secret", raw)

    def test_odd_enum_values_are_cut_down(self):
        self.hook("session-end", {"session_id": S1, "reason": "x" * 300 + " $(rm -rf /)"})
        rec = self.lines()[-1]
        self.assertLessEqual(len(rec["reason"]), 32)
        self.assertRegex(rec["reason"], r"^[a-z0-9_]*$")

    def test_bad_task_id_writes_nothing(self):
        for task in ("../x", "a/b", "", ".", "x" * 200):
            with self.subTest(task=task):
                self.hook("session-start", fixture("sessionstart-startup.json"), task=task)
        self.assertEqual(os.listdir(self.records), [])

    def test_missing_records_folder_is_not_created(self):
        os.rmdir(self.records)
        self.hook("session-start", fixture("sessionstart-startup.json"))
        self.assertFalse(os.path.exists(self.records))

    def test_torn_last_line_is_skipped(self):
        self.hook("session-start", fixture("sessionstart-startup.json"))
        with open(usage.side_path(self.records, "T1"), "a") as f:
            f.write('{"ts": "2026-12-20T')
        self.assertEqual(len(self.lines()), 1)
        self.hook("prompt", {"session_id": S1})        # a later line still reads
        self.assertEqual([r["kind"] for r in self.lines()], ["session", "busy"])


class Usage(Base):
    def test_status_line_numbers(self):
        out = self.hook("status", fixture("statusline.json"))
        rec = self.lines()[-1]
        self.assertEqual(rec["kind"], "usage")
        self.assertEqual(rec["session"], S2)
        self.assertEqual(rec["ctx_pct"], 4)
        self.assertEqual(rec["ctx_tokens"], 2 + 16361 + 24261)
        self.assertEqual(rec["window"], 1000000)
        self.assertAlmostEqual(rec["cost_usd"], 0.00364251)
        self.assertEqual(rec["billing"], "subscription")      # rate_limits present
        self.assertEqual(rec["model"], "claude-haiku-5-5")
        self.assertIn("4%", out)                                # a status line is printed

    def test_first_status_line_is_unknown(self):
        self.hook("status", fixture("statusline-first.json"))
        rec = self.lines()[-1]
        self.assertIsNone(rec["ctx_pct"])
        self.assertIsNone(rec["ctx_tokens"])
        self.assertEqual(rec["billing"], "unknown")

    def test_api_key_means_api_billing(self):
        self.env["ANTHROPIC_API_KEY"] = "sk-test"
        self.hook("status", fixture("statusline-first.json"))
        rec = self.lines()[-1]
        self.assertEqual(rec["billing"], "api")
        self.assertNotIn("sk-test", open(usage.side_path(self.records, "T1")).read())

    def test_redraw_with_same_numbers_writes_once(self):
        for _ in range(5):
            self.hook("status", fixture("statusline.json"))
        self.assertEqual(len(self.lines()), 1)
        changed = fixture("statusline.json")
        changed["cost"]["total_cost_usd"] = 0.01
        self.hook("status", changed)
        self.assertEqual(len(self.lines()), 2)

    def test_compaction_and_peak_from_the_session_log(self):
        log = transcript(os.path.join(self.tmp, "s1.jsonl"), peaks=(30000, 81000, 12000),
                         compactions=1)
        self.hook("pre-compact", fixture("precompact.json", transcript_path=log))
        kinds = {r["kind"]: r for r in self.lines()}
        self.assertEqual(kinds["compact"]["trigger"], "manual")
        self.assertEqual(kinds["peak"]["peak_tokens"], 81000)
        self.assertEqual(kinds["peak"]["compactions"], 1)

    def test_missing_transcript_still_records_the_compaction(self):
        self.hook("pre-compact", fixture("precompact.json", transcript_path="/nonexistent"))
        self.assertEqual([r["kind"] for r in self.lines()], ["compact"])


class Busy(Base):
    def test_prompt_failure_end(self):
        self.hook("prompt", {"session_id": S1, "prompt": "x"})
        self.hook("stop-failure", {"session_id": S1, "error": "rate_limit"})
        self.hook("session-end", {"session_id": S1, "reason": "clear"})
        got = [(r["state"], r["source"]) for r in self.lines()]
        self.assertEqual(got, [("busy", "UserPromptSubmit"), ("idle", "StopFailure"),
                               ("ended", "SessionEnd")])
        self.assertEqual(self.lines()[1]["error"], "rate_limit")
        self.assertEqual(self.lines()[2]["reason"], "clear")

    def test_session_end_scans_the_log(self):
        log = transcript(os.path.join(self.tmp, "s.jsonl"), peaks=(5000, 7000))
        self.hook("session-end", {"session_id": S1, "reason": "other", "transcript_path": log})
        peak = [r for r in self.lines() if r["kind"] == "peak"]
        self.assertEqual(peak[0]["peak_tokens"], 7000)

    def test_actor_is_recorded(self):
        self.hook("prompt", {"session_id": S1})
        self.assertEqual(self.lines()[-1]["actor"], "worker:fb-t1")


class SharedStop(Base):
    """Stop is shared with H4: one program, H4 decides first, idle only when the turn ends."""

    def stop(self, last, active=False):
        out = io.StringIO()
        ev = {"session_id": S1, "hook_event_name": "Stop", "stop_hook_active": active,
              "transcript_path": "/nonexistent", "last_assistant_message": last}
        code = entry.main(["stop", "--task", "T1", "--records", self.records],
                          stdin=io.StringIO(json.dumps(ev)), stdout=out)
        self.assertEqual(code, 0)
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_turn_end_with_status_is_idle(self):
        self.assertIsNone(self.stop("STATUS: Done"))
        self.assertEqual([(r["state"], r["source"]) for r in self.lines()], [("idle", "Stop")])

    def test_h4_block_is_not_idle(self):
        self.assertEqual(self.stop("no report")["decision"], "block")
        self.assertEqual(self.lines(), [])

    def test_h4_second_try_ends_and_is_idle(self):
        self.assertNotIn("decision", self.stop("no report", active=True))
        self.assertEqual(self.lines()[-1]["state"], "idle")

    def test_busy_write_failure_does_not_change_h4(self):
        os.chmod(self.records, 0o500)
        self.addCleanup(os.chmod, self.records, 0o700)
        self.assertIsNone(self.stop("STATUS: Done"))
        self.assertEqual(self.stop("no report")["decision"], "block")

    def test_plain_stop_without_usage_args_still_works(self):
        out = io.StringIO()
        entry.main(["stop"], stdin=io.StringIO(json.dumps({"last_assistant_message": "hi"})),
                   stdout=out)
        self.assertEqual(json.loads(out.getvalue())["decision"], "block")


class Summary(Base):
    def test_every_session_of_the_task_after_clear(self):
        log = transcript(os.path.join(self.tmp, "s1.jsonl"), peaks=(90000,), compactions=1)
        self.hook("session-start", fixture("sessionstart-startup.json"))
        self.hook("status", fixture("statusline.json", session_id=S1))
        self.hook("pre-compact", fixture("precompact.json", transcript_path=log))
        self.hook("session-start", fixture("sessionstart-compact.json"))
        self.hook("session-end", {"session_id": S1, "reason": "clear"})
        self.hook("session-start", fixture("sessionstart-clear.json"))      # new id S2
        self.hook("status", fixture("statusline.json"))
        s = usage.summary(self.records, "T1")
        self.assertEqual(sorted(s["sessions"]), sorted([S1, S2]))
        one, two = s["sessions"][S1], s["sessions"][S2]
        self.assertEqual(one["compactions"], 1)
        self.assertEqual(one["peak_tokens"], 90000)
        self.assertEqual(one["peak_pct"], 9)              # 90,000 of 1,000,000
        self.assertEqual(one["busy"], "ended")
        self.assertEqual(two["ctx_pct"], 4)
        self.assertEqual(two["compactions"], 0)
        self.assertEqual(two["billing"], "subscription")
        self.assertAlmostEqual(s["cost_usd"], 2 * 0.00364251)
        self.assertEqual(s["compactions"], 1)
        self.assertEqual(s["peak_pct"], 9)
        self.assertEqual(s["billing"], "subscription")

    def test_unknown_before_the_first_turn(self):
        self.hook("session-start", fixture("sessionstart-startup.json"))
        one = usage.summary(self.records, "T1")["sessions"][S1]
        self.assertIsNone(one["ctx_pct"])
        self.assertIsNone(one["peak_pct"])
        self.assertIsNone(one["cost_usd"])
        self.assertEqual(one["billing"], "unknown")

    def test_no_file(self):
        self.assertEqual(usage.summary(self.records, "T9")["sessions"], {})


class ReviewFixes(Base):
    """Fresh-read review findings 1 and 2."""

    def test_status_text_survives_a_failed_write(self):
        os.chmod(self.records, 0o500)
        self.addCleanup(os.chmod, self.records, 0o700)
        self.assertIn("ctx 4%", self.hook("status", fixture("statusline.json")))

    def test_session_end_writes_ended_before_the_log_scan(self):
        order = []
        real = usage.transcript_peak

        def slow(path):
            order.append([r["kind"] for r in self.lines()])
            raise MemoryError("too big")             # any failure: the busy line is kept
        usage.transcript_peak = slow
        self.addCleanup(setattr, usage, "transcript_peak", real)
        self.hook("session-end", {"session_id": S1, "reason": "other", "transcript_path": "/x"})
        self.assertEqual(order, [["busy"]])
        self.assertEqual([r["state"] for r in self.lines()], ["ended"])


class FailOpen(Base):
    """A usage hook that fails never blocks the agent: exit 0, no block, no deny."""

    def run_prog(self, *args, stdin="{}", env=None):
        return subprocess.run([sys.executable, "-I", "-S", "-B", USAGE_RUN, *args],
                              input=stdin, capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, **(env or {})))

    def test_bad_input_is_silent(self):
        for event in usage.EVENTS:
            for stdin in ("{not json", "[]", '"x"', ""):
                with self.subTest(event=event, stdin=stdin):
                    p = self.run_prog(event, "--task", "T1", "--records", self.records,
                                      stdin=stdin)
                    self.assertEqual(p.returncode, 0)
                    self.assertNotIn("block", p.stdout)
                    self.assertNotIn("deny", p.stdout)
                    self.assertEqual(p.stderr, "")

    def test_bad_arguments_are_silent(self):
        for args in ([], ["nonsense"], ["prompt", "--bogus"], ["prompt", "--task"]):
            with self.subTest(args=args):
                p = self.run_prog(*args)
                self.assertEqual((p.returncode, p.stderr), (0, ""))
                self.assertNotIn("block", p.stdout)

    def test_unwritable_side_file_is_silent(self):
        os.chmod(self.records, 0o500)
        self.addCleanup(os.chmod, self.records, 0o700)
        p = self.run_prog("prompt", "--task", "T1", "--records", self.records,
                          stdin=json.dumps({"session_id": S1}))
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def test_status_line_always_prints_a_line(self):
        p = self.run_prog("status", "--task", "T1", "--records", self.records, stdin="{bad")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stdout.strip())

    def test_broken_package_is_silent(self):
        """A copy of the package whose usage module cannot import: still exit 0, no output."""
        import shutil
        pkg = os.path.join(self.tmp, "copy", "flowbook")
        shutil.copytree(os.path.join(os.path.dirname(HERE), "flowbook"), pkg,
                        ignore=shutil.ignore_patterns("__pycache__"))
        with open(os.path.join(pkg, "hooks", "usage.py"), "w") as f:
            f.write("raise RuntimeError('broken')\n")
        p = subprocess.run([sys.executable, "-I", "-S", "-B",
                            os.path.join(pkg, "hooks", "usage_run.py"), "prompt"],
                           input="{}", capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def test_real_program_writes(self):
        p = self.run_prog("session-start", "--task", "T1", "--records", self.records,
                          stdin=json.dumps(fixture("sessionstart-clear.json")))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.lines()[0]["source"], "clear")


class AgentCannotWrite(unittest.TestCase):
    """The side file is under the records folder, which the enforcement hooks protect from agent
    tool calls (rule_paths); the usage hooks are not tool calls, so no rule change is needed."""

    def test_agent_write_to_side_file_is_denied(self):
        from hooks_fixture import HookBase, pre
        case = type("Case", (HookBase,), {"runTest": lambda self: None})()
        case.setUp()
        try:
            side = os.path.join(case.root, ".flowbook", "records", "usage", "T1.jsonl")
            for tool, inp in (("Write", {"file_path": side, "content": "{}"}),
                              ("Bash", {"command": f"echo '{{}}' >> {side}"})):
                with self.subTest(tool=tool):
                    reason = entry.judge(pre(tool, inp, case.root), case.ctx)
                    self.assertIsNotNone(reason)
        finally:
            case.doCleanups()


class Builder(FixtureCase):        # a real project: the builder always reads its config (PBK)
    AUTH = {"commit": "human", "push": "human", "open_change_request": "human",
            "post": "outbox", "paid_build": "approval"}

    def build(self, **kw):
        return settings.worker_settings(task="T7", project=str(self.project), worktrees=["/w/t7"],
                                        python="/usr/bin/python3", authority=self.AUTH,
                                        records="/p/home/.flowbook/records", **kw)

    def test_usage_hooks_in_worker_settings(self):
        s = self.build()
        self.assertEqual(set(s), {"hooks", "statusLine"})
        self.assertEqual(set(s["hooks"]), {"PreToolUse", "Stop", "SessionStart", "PreCompact",
                                           "UserPromptSubmit", "StopFailure", "SessionEnd"})
        tail = "--task T7 --records /p/home/.flowbook/records"
        self.assertEqual(s["statusLine"]["type"], "command")
        self.assertIn(f"{settings.USAGE_RUN_PY} status {tail}", s["statusLine"]["command"])
        for key, event in (("SessionStart", "session-start"), ("PreCompact", "pre-compact"),
                           ("UserPromptSubmit", "prompt"), ("StopFailure", "stop-failure"),
                           ("SessionEnd", "session-end")):
            with self.subTest(key=key):
                (group,) = s["hooks"][key]
                (h,) = group["hooks"]
                self.assertTrue(h["command"].startswith("/usr/bin/python3 -I -S -B "))
                self.assertIn(f"{settings.USAGE_RUN_PY} {event} {tail}", h["command"])
        (stop,) = s["hooks"]["Stop"][0]["hooks"]               # one Stop hook, shared with H4
        self.assertIn(f"{settings.RUN_PY} stop {tail}", stop["command"])

    def test_usage_off_gives_the_t16_shape(self):
        s = self.build(usage=False)
        self.assertEqual(set(s), {"hooks"})
        self.assertEqual(set(s["hooks"]), {"PreToolUse", "Stop"})
        self.assertTrue(s["hooks"]["Stop"][0]["hooks"][0]["command"].endswith(" stop"))

    def test_builder_writes_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            old = os.environ.get("HOME")
            os.environ["HOME"] = home
            try:
                self.build()
                settings.manager_settings(project="/p/home", python="/usr/bin/python3",
                                          records="/p/home/.flowbook/records")
            finally:
                if old is None:
                    del os.environ["HOME"]
                else:
                    os.environ["HOME"] = old
            self.assertEqual(os.listdir(home), [])


if __name__ == "__main__":
    unittest.main()
