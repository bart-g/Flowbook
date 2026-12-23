"""HSI rounds 3 and 4 (decision M2-14, review round 2): the adapter writes the hook settings file.

Herdr types the start command into the pane, and macOS cuts a typed line at 1,024 bytes
(EV/live-check.md), so the settings cannot go inline. `spawn` checks the caller's builder text,
rebuilds it with `settings_file=<file>` and, after the name check, right before the agent
starts, writes it to `<records>/usage/settings/<name>-<tag>.json`: one new file per start,
created exclusively, mode 0600 (a folder the hooks stop agents from writing). A start that fails
removes its file; a good start removes the older files of that name. The start line is checked
against the limit with a margin.
"""

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from flowbook.adapters import guards as G
from flowbook.adapters import herdr as H
from flowbook.adapters.herdr_fake import FakeHerdr
from flowbook.adapters.hook_file import HookFile, main_checkout
from flowbook.hooks import settings as S

import adapter_fixture as F

ROOT = Path(__file__).resolve().parent.parent
PROJECT = F.project()
WT = "/scratch/repo/wt/t1"
RECORDS = S._from_config(PROJECT)[1].path
FOLDER = os.path.join(RECORDS, "usage", "settings")


def herdr_line(argv):
    """The line Herdr types: each argument in POSIX single quotes (EV/live-check.md)."""
    return " ".join(shlex.quote(a) for a in argv)


def files(name=None):
    names = sorted(os.listdir(FOLDER)) if os.path.isdir(FOLDER) else []
    return [n for n in names if name is None or re.fullmatch(re.escape(name) + r"-[0-9a-f]{8}\.json", n)]


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(shutil.rmtree, os.path.join(RECORDS, "usage"), True)

    def spawn(self, text=None, name="t1", args=(), fake=None, **kw):
        fake = fake or FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        where = kw or {"repo_workspace": "w0", "repo": PROJECT, "branch": "br-" + name,
                       "base": "main"}
        b.spawn(name, path=WT, model="haiku", actor="worker:" + name, task="T1",
                hook_settings=F.hooks(WT) if text is None else text, args=args, **where)
        return b, fake

    def file_of(self, fake, name="t1"):
        return fake.agents[name]["args"][3]


class SettingsFile(Base):
    def test_the_agent_gets_its_own_file_and_only_that(self):
        _, fake = self.spawn()
        args = fake.agents["t1"]["args"]
        self.assertEqual(args[:3], ["--model", "haiku", "--settings"])
        self.assertEqual(len(args), 4)
        self.assertEqual(os.path.dirname(args[3]), FOLDER)
        self.assertEqual(files("t1"), [os.path.basename(args[3])])

    def test_the_file_holds_the_rebuilt_text_naming_itself(self):
        _, fake = self.spawn()
        file = self.file_of(fake)
        with open(file) as f:
            text = f.read()
        self.assertEqual(text, S.worker_settings_json("T1", PROJECT, [WT], python=sys.executable,
                                                      settings_file=file))
        self.assertIn("--settings-file " + file, text)

    def test_mode_0600_in_a_folder_of_0700(self):
        _, fake = self.spawn()
        self.assertEqual(stat.S_IMODE(os.stat(self.file_of(fake)).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(FOLDER).st_mode), 0o700)

    def test_it_lives_in_the_records_folder_under_usage(self):
        """Records: protected by the hooks; usage/ is in the records repo's .gitignore."""
        _, fake = self.spawn()
        self.assertTrue(self.file_of(fake).startswith(RECORDS + os.sep + "usage" + os.sep))

    def test_the_callers_object_is_never_written(self):
        class Liar(str):
            pass
        with self.assertRaises(H.Refused):
            self.spawn(Liar(F.hooks(WT)))
        self.assertEqual(files(), [])

    def test_kept_after_stop_and_replaced_by_the_next_start(self):
        b, fake = self.spawn()
        first = self.file_of(fake)
        ws = b.status("t1")["workspace"]
        b.stop("t1")
        self.assertTrue(os.path.isfile(first))
        self.spawn(fake=fake, workspace=ws, repo=PROJECT)
        second = self.file_of(fake)
        self.assertNotEqual(first, second)
        self.assertEqual(files("t1"), [os.path.basename(second)])


class OneFilePerStart(Base):
    """R2-N4: two starts of one name never share a file, and a file is never replaced."""

    def test_two_starts_get_two_files_created_exclusively(self):
        a = HookFile(F.hooks(WT), WT, "T1", PROJECT, "t1")
        b = HookFile(F.hooks(WT), WT, "T1", PROJECT, "t1")
        self.assertNotEqual(a.path, b.path)
        a.write()
        b.write()
        with self.assertRaises(H.Refused) as cm:
            a.write()                       # the same path again: O_EXCL
        self.assertEqual(cm.exception.code, "hook_file")
        self.assertEqual(len(files("t1")), 2)

    def test_a_link_at_the_path_is_refused_never_followed(self):
        h = HookFile(F.hooks(WT), WT, "T1", PROJECT, "t1")
        os.makedirs(FOLDER, mode=0o700)
        with tempfile.NamedTemporaryFile("w", delete=False) as other:
            other.write("keep\n")
        self.addCleanup(os.remove, other.name)
        os.symlink(other.name, h.path)
        with self.assertRaises(H.Refused):
            h.write()
        with open(other.name) as f:
            self.assertEqual(f.read(), "keep\n")

    def test_a_good_start_removes_older_files_of_that_name_only(self):
        os.makedirs(FOLDER, mode=0o700)
        for n in ("t1-deadbeef.json", "t1.json", ".t1.json.flowbook-tmp", "t1-x-deadbeef.json",
                  "t2-deadbeef.json"):
            Path(FOLDER, n).write_text("old\n")
        _, fake = self.spawn()
        self.assertEqual(sorted(os.listdir(FOLDER)),
                         sorted([os.path.basename(self.file_of(fake)), "t1-x-deadbeef.json",
                                 "t2-deadbeef.json"]))


class Refusals(Base):
    def test_a_running_agent_keeps_its_file(self):
        b, fake = self.spawn()
        before = files()
        with self.assertRaises(H.Refused) as cm:
            self.spawn(F.hooks(WT, paid_builds=["make x*"]), fake=fake)
        self.assertEqual(cm.exception.code, "name_in_use")
        self.assertEqual(files(), before)

    def test_refused_inputs_write_nothing(self):
        for kw in ({"args": ["--settings", "/tmp/x.json"]}, {"args": ["--add-dir", "/no/such"]},
                   {"text": "{}"}):
            with self.subTest(kw=kw):
                with self.assertRaises(H.Refused):
                    self.spawn(**kw)
                self.assertEqual(files(), [])

    def test_a_link_above_the_settings_folder_is_refused(self):
        """R2-N1: <records>/usage as a link to another folder."""
        usage = os.path.join(RECORDS, "usage")
        with tempfile.TemporaryDirectory() as elsewhere:
            os.symlink(elsewhere, usage)
            self.addCleanup(lambda: os.path.islink(usage) and os.remove(usage))
            fake = FakeHerdr()
            with self.assertRaises(H.Refused) as cm:
                self.spawn(fake=fake)
            self.assertEqual(cm.exception.code, "hook_file")
            self.assertEqual(os.listdir(elsewhere), [])
            self.assertNotIn("agent.start", fake.methods())

    def test_a_missing_records_folder_is_refused_not_made(self):
        """R2-N2: `flowbook init` makes the records folder, with its repo and .gitignore."""
        other = F.project("no records")
        records = S._from_config(other)[1].path
        os.rmdir(records)
        self.addCleanup(os.makedirs, records, exist_ok=True)
        fake = FakeHerdr()
        with self.assertRaises(H.Refused) as cm:
            self.spawn(F.hooks(WT, repo=other), fake=fake, repo_workspace="w0", repo=other,
                       branch="b", base="main")
        self.assertEqual(cm.exception.code, "bad_hook_settings")
        self.assertIn("flowbook init", str(cm.exception))
        self.assertFalse(os.path.exists(records))
        self.assertNotIn("agent.start", fake.methods())

    @unittest.skipIf(os.geteuid() == 0, "root can write anywhere")
    def test_a_write_error_is_refused_with_its_own_code(self):
        """R2-N3: not a raw OSError."""
        usage = os.path.dirname(FOLDER)
        os.makedirs(usage)
        os.chmod(usage, 0o500)                    # settings/ cannot be made
        self.addCleanup(os.chmod, usage, 0o700)
        fake = FakeHerdr()
        with self.assertRaises(H.Refused) as cm:
            self.spawn(fake=fake)
        self.assertEqual(cm.exception.code, "hook_file")
        self.assertIn("PermissionError", str(cm.exception))
        self.assertNotIn("agent.start", fake.methods())


class FailedStart(Base):
    """R2-N6: a start that fails leaves no file; a trust refusal keeps it (the agent runs)."""

    def test_agent_start_fails(self):
        fake = FakeHerdr()

        def fail(*a, **kw):
            raise H.HerdrError("boom", "agent.start failed")
        fake.m_agent_start = fail
        with self.assertRaises(H.HerdrError):
            self.spawn(fake=fake)
        self.assertEqual(files(), [])

    def test_a_trust_refusal_keeps_the_file_the_waiting_agent_uses(self):
        fake = FakeHerdr(trusted=())
        with self.assertRaises(H.Refused) as cm:
            self.spawn(fake=fake)
        self.assertEqual(cm.exception.code, "trust_dialog")
        self.assertEqual(len(files("t1")), 1)


class ProjectFromTheWorktree(Base):
    """R2-N5: with workspace= and no repo, --project must be the worktree's main checkout."""

    def setUp(self):
        super().setUp()
        self.wt = os.path.join(PROJECT, "wt-in")
        os.makedirs(self.wt, exist_ok=True)

    def spawn_in(self, text, repo=None):
        fake = FakeHerdr()
        ws = fake.call("workspace.create", {"cwd": self.wt})["workspace"]["workspace_id"]
        b = H.HerdrBackend(fake, poll_s=0)
        kw = {} if repo is None else {"repo": repo}
        b.spawn("t1", workspace=ws, path=self.wt, model="haiku", actor="worker:t1", task="T1",
                hook_settings=text, **kw)
        return fake

    def test_the_project_comes_from_git(self):
        self.assertEqual(os.path.realpath(main_checkout(self.wt)), os.path.realpath(PROJECT))
        fake = self.spawn_in(F.hooks(self.wt))
        self.assertIn("t1", fake.agents)

    def test_another_project_is_refused(self):
        other = F.project("other")
        with self.assertRaises(H.Refused) as cm:
            self.spawn_in(F.hooks(self.wt, repo=other))
        self.assertIn("--project", str(cm.exception))

    def test_no_repo_and_no_git_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(H.Refused) as cm:
                main_checkout(d)
            self.assertIn("repo", str(cm.exception))
            with self.assertRaises(H.Refused):
                main_checkout(os.path.join(d, "missing"))


class StartLine(Base):
    def test_the_line_is_short_and_under_the_limit_with_a_margin(self):
        self.assertLessEqual(G.START_LINE_MAX, 1024 - 200)
        _, fake = self.spawn()
        line = herdr_line(["claude"] + fake.agents["t1"]["args"])
        self.assertLess(len(line.encode()), 300, line)

    def test_a_line_over_the_limit_is_refused_before_any_call(self):
        with tempfile.TemporaryDirectory() as d:
            deep = os.path.join(d, *(["a" * 60] * 14))
            os.makedirs(deep)
            fake = FakeHerdr()
            with self.assertRaises(H.Refused) as cm:
                self.spawn(args=["--add-dir", deep], fake=fake)
        self.assertEqual(cm.exception.code, "line_too_long")
        self.assertIn("1024", str(cm.exception))
        self.assertEqual(fake.methods(), [])
        self.assertEqual(files(), [])

    def test_the_guard_counts_bytes_of_the_quoted_line(self):
        self.assertEqual(G.check_start_line("claude", ["--model", "haiku"]), "claude --model haiku")
        with self.assertRaises(G.Refused):
            G.check_start_line("claude", ["--x", "é" * G.START_LINE_MAX])


class UsageShapes(Base):
    """S4: the builder's T29 shape (status line and usage hooks) and the T16 shape both pass."""

    def test_both_worker_shapes_are_accepted_and_kept(self):
        for usage in (True, False):
            with self.subTest(usage=usage):
                b, fake = self.spawn(F.hooks(WT, usage=usage))
                with open(self.file_of(fake)) as f:
                    written = json.load(f)
                self.assertEqual("statusLine" in written, usage)
                self.assertEqual(sorted(written["hooks"]),
                                 sorted(json.loads(F.hooks(WT, usage=usage))["hooks"]))
                b.stop("t1")

    def test_manager_settings_are_refused(self):
        for text in (json.dumps(S.manager_settings(PROJECT), indent=2) + "\n",
                     json.dumps(S.manager_settings(PROJECT, prefix="fb-"), indent=2) + "\n"):
            with self.assertRaises(H.Refused) as cm:
                self.spawn(text)
            self.assertEqual(cm.exception.code, "bad_hook_settings")

    def test_a_status_line_added_by_hand_is_refused(self):
        obj = json.loads(F.hooks(WT, usage=False))
        obj["statusLine"] = {"type": "command", "command": "true"}
        with self.assertRaises(H.Refused):
            self.spawn(json.dumps(obj, indent=2) + "\n")
        obj = json.loads(F.hooks(WT))
        obj["statusLine"]["command"] = "true"
        with self.assertRaises(H.Refused):
            self.spawn(json.dumps(obj, indent=2) + "\n")


class TheHooksProtectTheFile(Base):
    """A recorded PreToolUse input (tests/fixtures/hooks/01), pointed at the settings file and run
    through the real hook command the file holds: the write is denied by the path rule."""

    def hook(self, file, tool_input, tool="Edit"):
        with open(file) as f:
            cmd = json.load(f)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        case = json.loads((ROOT / "tests/fixtures/hooks/01-edit-ignored-notes.json").read_text())
        event = dict(case["input"], cwd=WT, tool_name=tool, tool_input=tool_input)
        p = subprocess.run(shlex.split(cmd), input=json.dumps(event), capture_output=True,
                           text=True, timeout=60, env={"PATH": os.environ.get("PATH", ""),
                                                       "HOME": os.path.expanduser("~")})
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout.strip() else None

    def test_an_agent_write_to_its_settings_file_is_denied(self):
        _, fake = self.spawn()
        file = self.file_of(fake)
        cases = [("Edit", {"file_path": file, "old_string": "hooks", "new_string": "x",
                           "replace_all": False}),
                 ("Write", {"file_path": file, "content": "{}"}),
                 ("Write", {"file_path": os.path.join(FOLDER, "t2-deadbeef.json"), "content": "{}"}),
                 ("Bash", {"command": f"rm {shlex.quote(file)}"})]
        for tool, tool_input in cases:
            with self.subTest(tool=tool, target=str(tool_input)[:60]):
                out = self.hook(file, tool_input, tool)
                self.assertIsNotNone(out)
                self.assertEqual(out["permissionDecision"], "deny")
                reason = out["permissionDecisionReason"]
                self.assertIn("writes", reason)                 # the path rule, not an error
                self.assertNotIn("hook error", reason)


class NoPathFromTheCaller(unittest.TestCase):
    def test_spawn_takes_no_settings_path(self):
        import inspect
        params = inspect.signature(H.HerdrBackend.spawn).parameters
        self.assertEqual([p for p in params if "setting" in p or "file" in p], ["hook_settings"])

    def test_a_caller_text_naming_a_file_is_refused(self):
        with self.assertRaises(H.Refused):
            G.check_hook_settings(F.hooks(WT, settings_file="/tmp/x.json"), WT, "T1", name="t1")

    def test_the_pbk_place_is_marked(self):
        src = (ROOT / "flowbook/adapters/guards.py").read_text()
        self.assertIn("PBK (decision M2-15)", src)


class Budgets(unittest.TestCase):
    """R2-N7: no adapter file passes 400 lines."""

    def test_adapter_files_are_at_most_400_lines(self):
        for path in sorted((ROOT / "flowbook/adapters").glob("*.py")):
            with self.subTest(path=path.name):
                self.assertLessEqual(len(path.read_text().splitlines()), 400)


if __name__ == "__main__":
    unittest.main()
