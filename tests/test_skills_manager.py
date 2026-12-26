"""The manager protocol skill (`skills/manager/`, task T13).

`SKILL.md` is loaded into every manager session, so it must stay small and must not drift from the
code. It points to `backend.md`, the calls to the backend adapter, and `finish.md`, how a task ends.
These tests check:

- every `flowbook ...` command the three files name parses with the real parser, with those arguments;
- every watcher call parses with the watcher's parser, and every adapter call in `backend.md` runs
  against the fake backend;
- `SKILL.md` covers what the task row asks and is under 1,000 words, counted like `wc -w` (M2-2);
- `SKILL.md` names no backend, tracker, code host, build tool or report style.
"""

import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flowbook import cli
from flowbook.adapters import herdr as H
from flowbook.adapters import watch as W
from flowbook.adapters.herdr_fake import FakeHerdr
from flowbook.hooks import settings
from flowbook.verbs.init import planned_files

sys.path.insert(0, os.path.dirname(__file__))
from test_skills_worker import FORBIDDEN_NAMES  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "skills", "manager")
CEILING = 1000
WATCH = "python3 -m flowbook.adapters.watch"

PLACEHOLDERS = {
    "task": "T1", "title": "a-title", "flow": "bug", "goal": "a-goal", "criterion": "works",
    "output": "code", "level": "L2", "reason": "because", "checkout": "/repo", "worktree": "/wt",
    "branch": "t1", "target": "main", "commit": "abc123", "kind": "ticket", "ref": "BUG-1",
    "worker": "proj-t1", "prefix": "proj-", "question": "which", "option": "this", "k": "1",
    "n": "1", "words": "yes", "text": "kept", "gate": "plan", "action": "approve",
    "code": "ABC123", "name": "m1", "project": "proj", "next": "--seen proj-a:12:gate:w1:p1 --agent proj-b:w2:p2",
    "model": "haiku", "other-task": "T2", "numbers": "1 2", "source": "review", "stage": "execute",
    "workspace": "w2", "worker-skill-folder": ROOT, "message": "hello",
}


def read(name):
    with open(os.path.join(FOLDER, name), encoding="utf-8") as f:
        return f.read()


def fill(text):
    def one(m):
        if m.group(1) not in PLACEHOLDERS:
            raise KeyError(f"unknown placeholder <{m.group(1)}>")
        return PLACEHOLDERS[m.group(1)]
    return re.sub(r"<([a-z][a-z-]*)>", one, text)


def joined(text):
    """Text with shell line continuations joined, so a long command is one line."""
    return re.sub(r"\\\n\s*", "", text)


def commands(text, start="flowbook "):
    """Every command that begins with `start`: inline code, or a line of its own."""
    text = joined(text)
    found = re.findall(r"`(" + re.escape(start) + r"[^`\n]+)`", text)
    return found + [ln.strip() for ln in text.splitlines() if ln.strip().startswith(start)]


def parse_problem(command):
    """None if the command parses to a runnable verb; otherwise the parser's message."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            args = cli.build_parser().parse_args(shlex.split(fill(command))[1:])
    except SystemExit:
        return err.getvalue().strip() or "parser exited"
    return None if getattr(args, "func", None) else "names a verb without a subcommand"


def every_file():
    return "\n".join(read(name) for name in ("SKILL.md", "backend.md", "finish.md"))


class Commands(unittest.TestCase):
    def test_every_command_parses(self):
        for command in commands(every_file()):
            with self.subTest(command=command):
                self.assertIsNone(parse_problem(command))

    def test_needed_commands_are_named(self):
        named = {" ".join(shlex.split(fill(c))[1:3]) for c in commands(read("SKILL.md"))}
        for needed in ("task new", "task status", "task show", "record answer", "record question",
                       "record raise", "record note", "render board", "stage abort"):
            self.assertIn(needed, named)
        self.assertTrue(any(c.startswith("flowbook check") for c in commands(read("SKILL.md"))))

    def test_task_new_gives_the_level_with_proposal_and_reason(self):
        new = [c for c in commands(read("SKILL.md")) if c.startswith("flowbook task new")]
        self.assertEqual(len(new), 1)
        for flag in ("--level ", "--level-proposed ", "--level-reason ", "--criteria ",
                     "--worker ", "--link ", "--repo "):
            self.assertIn(flag, new[0])
        repo = shlex.split(fill(new[0]))
        pairs = dict(p.split("=", 1) for p in repo[repo.index("--repo") + 1].split(","))
        self.assertEqual(set(pairs), {"id", "path", "worktree", "branch", "target", "base"})

    def test_a_human_command_needs_a_code(self):
        """M2-1: the manager may type a relayed one-time code; every other `human` call is for the
        human's own terminal and must say so in its sentence."""
        for name in ("SKILL.md", "finish.md"):
            text = joined(read(name))
            for command in commands(text):
                if shlex.split(command)[1] != "human" or "--code " in command:
                    continue
                with self.subTest(file=name, command=command):
                    before = " ".join(text[:text.index(command)].split())[-120:].lower()
                    self.assertIn("own terminal", before)

    def test_checker_catches_a_wrong_command(self):
        self.assertIsNotNone(parse_problem("flowbook task make <task>"))
        self.assertIsNotNone(parse_problem("flowbook record answer <task>"))
        self.assertIsNotNone(parse_problem("flowbook check --no-such-flag"))
        self.assertIsNone(parse_problem("flowbook task status <task>"))


class Finish(unittest.TestCase):
    """`finish.md` (decision M2-12): ship, close, follow-up rounds and cancel, loaded when needed."""

    def test_commands_are_named(self):
        named = {" ".join(shlex.split(fill(c))[1:3]) for c in commands(read("finish.md"))}
        for needed in ("task ship", "task close", "task round", "task cancel", "task status",
                       "human cancel", "human reopen", "human supersede", "human post", "human posted",
                       "record withdraw"):
            self.assertIn(needed, named)

    def test_the_skill_points_to_it_once(self):
        self.assertEqual(read("SKILL.md").count("`finish.md`"), 1)

    def test_it_is_short_and_names_no_tool(self):
        text = read("finish.md")
        self.assertLess(len(text.split()), CEILING)
        for name in FORBIDDEN_NAMES:
            with self.subTest(name=name):
                self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text.lower()))


class ManagerStart(unittest.TestCase):
    """The line in `backend.md` that starts a manager with the turn-end guard (T29)."""

    def test_the_line_makes_the_guard_settings(self):
        lines = [ln for ln in joined(read("backend.md")).splitlines()
                 if "flowbook.hooks.settings manager" in ln]
        self.assertEqual(len(lines), 1)
        make, _, start = lines[0].partition(" && ")     # no start with empty settings on an error
        self.assertRegex(start, r'^FLOWBOOK_ACTOR=manager:<name> claude --settings "\$s"$')
        inner = re.fullmatch(r's="\$\((.+)\)"', make).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["init", "--dir", tmp, "--write"]), 0)
            for sid in ("context", "drafts", "post"):      # the review flow's skills: T19
                path = Path(tmp, ".flowbook", "skills", sid, "SKILL.md")
                path.parent.mkdir(parents=True)
                path.write_text("# stage\n", encoding="utf-8")
            argv = shlex.split(fill_with(inner, dict(PLACEHOLDERS, checkout=tmp)))
            self.assertEqual(argv[:3], ["python3", "-m", "flowbook.hooks.settings"])
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(settings._main(argv[3:], out, err), 0, err.getvalue())
        self.assertEqual(set(json.loads(out.getvalue())["hooks"]), {"Stop", "UserPromptSubmit"})
        self.assertIn("--prefix proj-", out.getvalue())


class Watcher(unittest.TestCase):
    def calls(self):
        return commands(read("SKILL.md"), WATCH)

    def test_calls_parse(self):
        self.assertGreaterEqual(len(self.calls()), 2)          # the first run, and a later one
        for call in self.calls():
            with self.subTest(call=call):
                a = W.parser().parse_args(shlex.split(fill(call))[3:])
                self.assertEqual(a.prefix, ["proj-"])
                self.assertLess(a.idle_s, a.max_s)
                self.assertLess(a.max_s + W.GRACE_S, 600)      # under the longest shell call
        first, later = self.calls()[:2]
        self.assertIn("--agent <worker>", first)
        self.assertIn("<next>", later)
        self.assertNotIn("--agent", later)                     # `next` replaces it

    def test_every_reason_is_explained(self):
        for reason in W.EXIT:
            with self.subTest(reason=reason):
                self.assertIn(f"`{reason}`", read("SKILL.md"))


class BackendCalls(unittest.TestCase):
    """Each shell block of backend.md that runs Python is run here, with the fake backend."""

    def blocks(self):
        out = re.findall(r"```sh\n(.*?)```", read("backend.md"), re.S)
        self.assertTrue(out)
        return [b for b in out if b.startswith("python3 -")]

    def run_block(self, block, fake, places):
        shell, _, stdin = fill_with(block, places).partition(" <<'EOF'\n")
        if stdin:
            self.assertTrue(stdin.endswith("\nEOF\n"))
            stdin = stdin[:-4]
        argv = shlex.split(shell)          # python3 - (code on stdin), or python3 -c <code>
        code, stdin = (stdin, "") if argv[1] == "-" else (argv[2], stdin)
        out = io.StringIO()
        with mock.patch.object(H, "SocketTransport", lambda *a, **k: fake), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out):
            exec(compile(code, "backend.md", "exec"), {"__name__": "__main__"})
        return out.getvalue()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.realpath(os.path.join(tmp.name, "repo"))
        self.wt = os.path.realpath(os.path.join(tmp.name, "wt"))
        os.makedirs(self.repo)
        os.makedirs(self.wt)
        subprocess.run(["git", "init", "-q", self.repo], check=True, timeout=30)
        for target, content in planned_files(Path(self.repo)):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            for skill in re.findall(r'skill = "(.+?)"', content):   # the project's own skills
                path = Path(self.repo, ".flowbook", skill)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# stage\n", encoding="utf-8")
        cfg = Path(self.repo, ".flowbook", "config.toml")     # PBK: the patterns are config
        cfg.write_text('paid_builds = ["make deploy*"]\n' + cfg.read_text(encoding="utf-8"),
                       encoding="utf-8")
        self.places = dict(PLACEHOLDERS, checkout=self.repo, worktree=self.wt)

    def find(self, word):
        found = [b for b in self.blocks() if word in b]
        self.assertEqual(len(found), 1, word)
        return found[0]

    def test_the_calls_run_in_order(self):
        fake = FakeHerdr()
        out = self.run_block(self.find("branch="), fake, self.places)
        self.assertIn("'workspace'", out)
        agent = fake.agents["proj-t1"]
        env = agent["env"]
        self.assertEqual((env["FLOWBOOK_ACTOR"], env["FLOWBOOK_AGENT"]), ("worker:proj-t1", "1"))
        self.assertIn("haiku", agent["args"])
        with open(agent["args"][agent["args"].index("--settings") + 1]) as f:    # M2-14 file
            settings = f.read()
        self.assertIn("pre-tool-use --task T1", settings)            # the worker has the hooks
        self.assertIn("--paid-build 'make deploy*'", settings)       # H2 gets the config's patterns
        self.run_block(self.find(".send("), fake, self.places)
        self.assertIn("hello", fake.panes[agent["pane"]]["screen"])
        out = self.run_block(self.find(".steer("), fake, self.places)
        self.assertIn("'rung': True", out)
        with open(os.path.join(self.wt, ".flowbook/staging/T1/inbox/1.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "USER: yes\n")
        self.run_block(self.find(".stop("), fake, self.places)
        self.assertNotIn("proj-t1", fake.agents)

    def test_after_the_trust_dialog(self):
        """The refusal names the workspace; once a person accepted, the same worker is prompted."""
        fake = FakeHerdr(trusted=())
        with self.assertRaises(H.Refused) as cm:
            self.run_block(self.find("branch="), fake, self.places)
        self.assertEqual(cm.exception.code, "trust_dialog")
        self.assertRegex(str(cm.exception), r"workspace w\d")
        fake._set("proj-t1", "idle", "\u276f ")                 # what the person's answer leaves
        self.run_block(self.find(".send("), fake, self.places)
        self.assertIn("hello", fake.panes[fake.agents["proj-t1"]["pane"]]["screen"])
        text = " ".join(read("backend.md").split())
        self.assertIn("start it again, send it the first message", text)

    def test_send_does_not_wait_for_the_turn(self):
        """The wait belongs to the watcher: the send call gives up after a few seconds."""
        self.assertRegex(self.find(".send("), r"timeout_s=[1-9]\b")

    def test_human_words_pass_unchanged(self):
        fake = FakeHerdr()
        self.run_block(self.find("branch="), fake, self.places)
        words = "it's \"B\", not $HOME `x` \\n"
        self.run_block(self.find(".steer("), fake, dict(self.places, words=words))
        with open(os.path.join(self.wt, ".flowbook/staging/T1/inbox/1.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), f"USER: {words}\n")

    def test_no_call_kills_forces_or_answers_a_dialog(self):
        for word in (r"force", r"\bkill", r"send_keys", r"\.control\("):
            for block in self.blocks():
                self.assertNotRegex(block, word)


def fill_with(text, places):
    return re.sub(r"<([a-z][a-z-]*)>", lambda m: places[m.group(1)], text)


class Covers(unittest.TestCase):
    """The task row: intake, level proposal, dispatch, wait on the watcher, relay, never approve."""

    def setUp(self):
        self.flat = " ".join(read("SKILL.md").split())

    def test_rules(self):
        for rule in (r"never approve",
                     r"relayed answer is never an approval",
                     r"`USER: <words>`",
                     r"(?i)more than one question.{0,80}survey",
                     r"never answer a (worker's )?dialog",
                     r"(?i)propose.{0,40}level",
                     r"600000"):
            with self.subTest(rule=rule):
                self.assertRegex(self.flat, rule)

    def test_points_to_the_backend_file(self):
        self.assertIn("`backend.md`", self.flat)


class Size(unittest.TestCase):
    def test_under_the_word_ceiling(self):
        words = len(read("SKILL.md").split())
        self.assertLess(words, CEILING, f"{words} words")

    def test_the_backend_file_is_short(self):
        self.assertLess(len(read("backend.md").split()), 600)


class Neutral(unittest.TestCase):
    def test_skill_names_no_tool(self):
        text = read("SKILL.md").lower()
        for name in FORBIDDEN_NAMES:
            with self.subTest(name=name):
                self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text))

    def test_backend_file_names_only_the_backend_and_its_client(self):
        text = read("backend.md").lower()
        for name in FORBIDDEN_NAMES:
            if name in ("herdr", "claude"):
                continue
            with self.subTest(name=name):
                self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text))


if __name__ == "__main__":
    unittest.main()
