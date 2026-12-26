"""HSI AC1 (decision M2-10): the Herdr adapter's one input for hook settings, on the fake.

`spawn(..., hook_settings=<text>)` takes only the exact text of `settings.worker_settings_json`
(docs/hooks.md, "What the adapter must check") and passes it inline itself, as one argument. The
general `--settings` argument is gone from the native-arg allow-list.
"""

import inspect
import json
import os
import shlex
import sys
import tempfile
import unittest

from flowbook.adapters import guards as G
from flowbook.adapters import herdr as H
from flowbook.adapters.herdr_fake import FakeHerdr
from flowbook.hooks import settings as S

import adapter_fixture as F

PROJECT = F.project()
WT = "/scratch/repo/wt/t1"
# Characters that could end, chain, substitute or redirect a shell command, in any quoting.
SHELL_ACTIVE = set(";|&$`\\<>()!#\n\r\t")


def built(**kw):
    """Builder output; authority, records and staging come from the project config."""
    args = dict(task="T1", project=PROJECT, worktrees=[WT], python=sys.executable,
                paid_builds=["make deploy*"])
    args.update(kw)
    return S.worker_settings_json(**args)


def as_builder_writes(obj):
    return json.dumps(obj, indent=2) + "\n"


def herdr_line(argv):
    """The command line as Herdr would type it if it quotes each arg in single quotes (its binary
    holds the POSIX escape '\\'' next to its shell names; not measured live)."""
    return " ".join(shlex.quote(a) for a in argv)


class Base(unittest.TestCase):
    def spawn(self, hook_settings, path=WT, args=(), task="T1", **kw):
        fake = FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        where = kw or {"repo_workspace": "w0", "repo": PROJECT, "branch": "br-t1", "base": "main"}

        def go():
            return b.spawn("t1", path=path, model="haiku", actor="worker:t1", task=task,
                           hook_settings=hook_settings, args=args, **where)
        return fake, go

    def refused(self, text, path=WT, code="bad_hook_settings", **kw):
        fake, go = self.spawn(text, path, **kw)
        with self.assertRaises(H.Refused) as cm:
            go()
        self.assertEqual(cm.exception.code, code, text)
        self.assertNotIn("worktree.create", fake.methods())
        self.assertNotIn("agent.start", fake.methods())
        return cm.exception


class Accepted(Base):
    def test_builder_output_reaches_the_agent_as_a_settings_file(self):
        """M2-14: a file the adapter wrote (tests/test_adapter_hook_file.py), not inline."""
        text = built()
        fake, go = self.spawn(text)
        self.assertEqual(go()["state"], "idle")
        args = fake.agents["t1"]["args"]
        self.assertEqual(args[:3], ["--model", "haiku", "--settings"])
        self.assertEqual(len(args), 4)
        with open(args[3]) as f:
            written = json.load(f)
        self.assertEqual(written, json.loads(built(settings_file=args[3])))

    def test_native_args_still_follow(self):
        with tempfile.TemporaryDirectory() as d:
            fake, go = self.spawn(built(), args=["--add-dir", d, "--permission-mode", "plan"])
            go()
            self.assertEqual(fake.agents["t1"]["args"][4:], ["--add-dir", d, "--permission-mode", "plan"])

    def test_paths_with_spaces_and_globs_pass_and_come_back_whole(self):
        wt = "/scratch/my repo/wt a"
        text = built(project=F.project("my repo"), worktrees=[wt, "/scratch/second"],
                     )                                  # the glob pattern comes from the config
        fake, go = self.spawn(text, path=wt, repo_workspace="w0", repo=F.project("my repo"),
                              branch="b", base="main")
        go()
        argv = ["claude"] + fake.agents["t1"]["args"]
        self.assertEqual(shlex.split(herdr_line(argv)), argv)

    def test_the_repo_given_to_spawn_is_the_project(self):
        fake, go = self.spawn(built(), repo=PROJECT, branch="br-t1", base="main")
        self.assertEqual(go()["state"], "idle")

    def test_the_file_is_made_from_the_rebuilt_text(self):
        """S3: never from the caller's object."""
        fake, go = self.spawn(built())
        go()
        file = fake.agents["t1"]["args"][3]
        with open(file) as f:
            self.assertEqual(f.read(), built(settings_file=file))


class Mandatory(Base):
    """S1, manager decision on question 1: never start a worker without the hooks."""

    def test_hook_settings_and_task_have_no_default(self):
        params = inspect.signature(H.HerdrBackend.spawn).parameters
        for name in ("hook_settings", "task"):
            self.assertIs(params[name].default, inspect.Parameter.empty, name)
            self.assertIs(params[name].kind, inspect.Parameter.KEYWORD_ONLY, name)

    def test_no_hooks_is_refused(self):
        e = self.refused(None)
        self.assertIn("never", str(e))

    def test_leaving_them_out_is_an_error_before_any_call(self):
        fake = FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        with self.assertRaises(TypeError):
            b.spawn("t1", path=WT, model="haiku", actor="worker:t1", repo_workspace="w0",
                    branch="b", base="main")
        self.assertEqual(fake.methods(), [])

    def test_spawn_in_an_existing_workspace(self):
        fake, go = self.spawn(built(), workspace="w1", repo=PROJECT)
        fake.m_workspace_create(cwd=PROJECT)
        go()
        self.assertEqual(fake.agents["t1"]["args"][2], "--settings")


class HandMade(Base):
    def test_hand_made_settings_are_refused(self):
        same = json.loads(built())
        for text in ('{"permissions": {"defaultMode": "bypassPermissions"}}', "{}", "", "null",
                     "not json", "[]", json.dumps(same), built().strip(), built() + "\n",
                     built().replace("  ", "   "), "\n" + built()):
            with self.subTest(text=text[:40]):
                self.refused(text)

    def test_only_text_is_taken(self):
        for value in (json.loads(built()), built().encode(), ["--settings", "x"], 1):
            with self.subTest(value=type(value).__name__):
                self.refused(value)

    def test_a_settings_file_hook_is_refused(self):
        """Check 3: --settings-file is absent, there is no file."""
        self.refused(built(settings_file="/tmp/worker.json"))

    def test_another_workers_worktree_is_refused(self):
        self.refused(built(worktrees=["/scratch/repo/wt/other"]))
        self.refused(built(), path="/scratch/repo/wt/t2")
        self.refused(built(), path=None, workspace="w1")

    def test_bad_task_id_is_refused(self):
        for task in ("../x", "", "-x", "T 1"):
            with self.subTest(task=task):
                # PBK: the builder refuses a bad task id itself, so change a good text by hand
                text = built().replace("--task T1", "--task " + json.dumps(shlex.quote(task))[1:-1])
                self.refused(text, task=task, code=None)

    def refused(self, text, path=WT, code="bad_hook_settings", **kw):
        if code is not None:
            return super().refused(text, path, code, **kw)
        fake, go = self.spawn(text, path, **kw)
        with self.assertRaises(H.Refused):
            go()
        self.assertNotIn("agent.start", fake.methods())

    def test_a_str_subclass_is_refused(self):
        """S3: a str subclass that lies in __eq__ and __ne__ cannot pass free-form settings."""
        class Liar(str):
            def __eq__(self, other):
                return True

            def __ne__(self, other):
                return False

            __hash__ = str.__hash__
        loose = json.loads(built())
        loose.update(permissions={"defaultMode": "bypassPermissions"}, env={"X": "1"})
        for text in (Liar(as_builder_writes(loose)), Liar(built())):
            with self.subTest(text=text[:20]):
                self.refused(text)

    def test_very_deep_json_is_refused_not_a_crash(self):
        """N1."""
        for text in ("[" * 100000 + "]" * 100000, "[" * 30000 + "]" * 30000,
                     '{"a": ' * 20000 + "1" + "}" * 20000):
            with self.subTest(n=len(text)):
                self.refused(text)

    def test_a_very_long_text_is_refused(self):
        # PBK: the builder refuses a hook command over 64 KiB itself; pad a good text by hand
        self.refused(built() + " " * G.MAX_HOOK_TEXT)


class TrustedInputs(Base):
    """S2: builder output made with loose inputs is refused. The interpreter is the one running
    Flowbook; authority, records and staging are those of the project config; project, task and
    worktree are those of the worker being started."""

    def test_another_python_is_refused(self):
        for python in ("/usr/bin/true", "/bin/echo", "/usr/bin/python3x"):
            with self.subTest(python=python):
                self.assertIn("Python", str(self.refused(built(python=python))))

    def test_looser_authority_is_refused(self):
        loose = {"commit": "agent", "push": "worker", "merge": "worker"}
        self.refused(built(authority=loose))
        self.refused(built(authority=dict(S._from_config(PROJECT)[0], push="agent")))
        text = built().replace("push=human", "push=agent")
        self.assertNotEqual(text, built())
        self.refused(text)

    def test_records_and_staging_elsewhere_are_refused(self):
        _, rs = S._from_config(PROJECT)
        for kw in ({"records": "/scratch/not-records"}, {"records": rs.path + "/x"},
                   {"records": rs.path, "staging": "/scratch/staging"},
                   {"records": rs.path, "staging": WT + "/other"}):
            with self.subTest(kw=kw):
                self.refused(built(**kw))

    def test_relative_paths_are_refused(self):
        """N5."""
        for kw in ({"records": "scratch/a"}, {"records": "~/x"},
                   {"approvals": "rel/approvals"}, {"approvals": "~/approvals"}):
            with self.subTest(kw=kw):
                self.refused(built(**kw))

    def test_approvals_only_in_the_projects_own_folder(self):
        self.refused(built(approvals="/scratch/approvals"))
        own = PROJECT + "/.flowbook/approvals"
        fake, go = self.spawn(built(approvals=own))
        self.assertEqual(go()["state"], "idle")

    def test_the_paid_build_list_is_the_configs(self):
        """PBK (decision M2-15): the caller can neither add a pattern nor drop one."""
        self.assertEqual(S.config_paid_builds(PROJECT, "T1"), ["make deploy*"])
        e = self.refused(built(paid_builds=["make extra*"]))
        self.assertIn("--paid-build", str(e))
        self.refused(built().replace(" --paid-build 'make deploy*'", ""))
        fake, go = self.spawn(built())
        self.assertEqual(go()["state"], "idle")

    def test_another_task_is_refused(self):
        self.refused(built(task="OTHER"))
        self.refused(built(), task="T2")

    def test_another_project_is_refused(self):
        other = F.project("other")
        self.refused(built(project=other), repo=PROJECT, branch="b", base="main")
        self.refused(built(), repo=other, branch="b", base="main")

    def test_a_project_without_config_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            e = self.refused(built().replace(PROJECT, d),         # PBK: the builder needs a config
                             repo_workspace="w0", repo=d, branch="b", base="main")
            self.assertIn("config", str(e))


class ExtraKeys(Base):
    def edited(self, change):
        obj = json.loads(built())
        change(obj)
        return as_builder_writes(obj)

    def test_keys_that_loosen_permissions_are_refused(self):
        changes = {
            "permissions": lambda o: o.update(permissions={"defaultMode": "bypassPermissions"}),
            "allow": lambda o: o.update(permissions={"allow": ["Bash(*)"]}),
            "env": lambda o: o.update(env={"PATH": "/tmp/evil"}),
            "sandbox off": lambda o: o.update(sandbox={"enabled": False}),
            "disable hooks": lambda o: o.update(disableAllHooks=True),
            "other event": lambda o: o["hooks"].update(PostToolUse=o["hooks"]["Stop"]),
            "event gone": lambda o: o["hooks"].pop("Stop"),
            "second entry": lambda o: o["hooks"]["PreToolUse"].append(
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}),
            "narrow matcher": lambda o: o["hooks"]["PreToolUse"][0].update(matcher="Edit"),
            "entry key": lambda o: o["hooks"]["PreToolUse"][0].update(allow=["Bash(*)"]),
            "hook key": lambda o: o["hooks"]["Stop"][0]["hooks"][0].update(once=True),
            "timeout": lambda o: o["hooks"]["PreToolUse"][0]["hooks"][0].update(timeout=1),
        }
        for what, change in changes.items():
            with self.subTest(what=what):
                self.refused(self.edited(change))

    def test_changed_hook_commands_are_refused(self):
        pre = lambda o: o["hooks"]["PreToolUse"][0]["hooks"][0]          # noqa: E731
        stop = lambda o: o["hooks"]["Stop"][0]["hooks"][0]               # noqa: E731
        changes = {
            "chained": lambda o: pre(o).update(command=pre(o)["command"] + "; rm -rf ~"),
            "and": lambda o: pre(o).update(command=pre(o)["command"] + " && true"),
            "no -I": lambda o: pre(o).update(command=pre(o)["command"].replace(" -I ", " ", 1)),
            "other script": lambda o: pre(o).update(command=pre(o)["command"].replace(
                S.RUN_PY, "/tmp/run.py")),
            "stop event": lambda o: pre(o).update(command=pre(o)["command"].replace(
                "pre-tool-use", "stop")),
            "stop hook": lambda o: stop(o).update(command="true"),
            "relative python": lambda o: [h.update(command=h["command"].replace(
                sys.executable, "python3")) for h in (pre(o), stop(o))],
            "unknown flag": lambda o: pre(o).update(command=pre(o)["command"] + " --allow-all x"),
            "authority twice": lambda o: pre(o).update(
                command=pre(o)["command"] + " --authority commit=agent"),
        }
        for what, change in changes.items():
            with self.subTest(what=what):
                self.refused(self.edited(change))


class Quoting(Base):
    """No value in the inline text can reach a shell as a command (AC1, last point)."""

    def test_values_with_shell_characters_are_refused(self):
        bad = ["$(touch /tmp/pwn)", "`id`", "a;b", "a|b", "a&b", "a>b", "a<b", "a'b", 'a"b',
               "a\\b", "a!b", "#a", "a\nb", "a\tb", "a(b)", "é"]
        for v in bad:
            for field in ("project", "worktree", "paid_build", "records", "authority"):
                kw, path = {}, WT
                if field == "project":
                    kw["project_as"] = "/scratch/" + v
                elif field == "worktree":
                    path = "/scratch/" + v
                    kw["worktrees"] = [path]
                elif field == "paid_build":
                    kw["paid_builds"] = ["make " + v]
                elif field == "records":
                    kw.update(records="/scratch/" + v, authority={}, staging="/s")
                else:
                    kw.update(authority={"commit": v}, records="/r", staging="/s")
                with self.subTest(field=field, v=v):
                    project_as = kw.pop("project_as", None)       # PBK: the builder refuses a
                    text = built(**kw)                            # folder with no config, so put
                    if project_as:                                # the path in a good text
                        text = text.replace(PROJECT, project_as)
                    self.refused(text, path=path)

    def test_accepted_inline_text_has_no_shell_active_character(self):
        for kw, path in (({}, WT), ({"worktrees": ["/s/a b"]}, "/s/a b")):   # pattern: the config's
            fake, go = self.spawn(built(**kw), path=path)
            go()
            with open(fake.agents["t1"]["args"][3]) as f:
                value = json.dumps(json.load(f))
            self.assertTrue(value.isascii())
            self.assertEqual(set(value) & SHELL_ACTIVE, set(), value)

    def test_guard_refuses_unsafe_inline_text_on_its_own(self):
        self.assertIsNone(G.SAFE_INLINE.fullmatch('{"a": "b; c"}'))
        self.assertIsNotNone(G.SAFE_INLINE.fullmatch('{"a": "b c*"}'))


class OneInput(Base):
    def test_settings_is_no_longer_a_native_arg(self):
        with tempfile.NamedTemporaryFile(suffix=".json") as f:
            for args in (["--settings", f.name], ["--settings", built()],
                         ["--settings", '{"permissions":{"allow":["Bash(*)"]}}']):
                with self.subTest(args=args[1][:30]):
                    fake, go = self.spawn(built(), args=args)
                    with self.assertRaises(H.Refused) as cm:
                        go()
                    self.assertEqual(cm.exception.code, "bad_args")
                    self.assertNotIn("worktree.create", fake.methods())
        self.assertNotIn("--settings", G.ARG_VALUES)

    def test_hooks_and_settings_together_are_refused(self):
        with tempfile.NamedTemporaryFile(suffix=".json") as f:
            fake, go = self.spawn(built(), args=["--settings", f.name])
            with self.assertRaises(H.Refused):
                go()
            self.assertNotIn("agent.start", fake.methods())

    def test_spawn_has_one_settings_input(self):
        params = inspect.signature(H.HerdrBackend.spawn).parameters
        self.assertEqual([p for p in params if "setting" in p or "hook" in p], ["hook_settings"])


class OneArgumentEach(Base):
    """N6: each native arg value is one plain word, whatever Herdr's quoting does with it."""

    def test_add_dir_with_whitespace_or_an_inner_flag_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a b", "a --settings x", "a\tb", "x -y"):
                folder = os.path.join(d, name)
                os.makedirs(folder)
                with self.subTest(name=name):
                    fake, go = self.spawn(built(), args=["--add-dir", folder])
                    with self.assertRaises(H.Refused) as cm:
                        go()
                    self.assertEqual(cm.exception.code, "bad_args")
                    self.assertNotIn("agent.start", fake.methods())


if __name__ == "__main__":
    unittest.main()
