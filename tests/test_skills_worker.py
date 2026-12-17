"""The worker protocol skill (`skills/worker/SKILL.md`, task T12).

The skill is loaded into every worker session, so it must stay small and must not drift from the
CLI. These tests check three things:

- every `flowbook ...` command the skill names parses with the real parser, with those arguments;
- the skill is at most 1,000 words, counted like `wc -w` (decision M2-2);
- the skill names no tracker, code host, build tool or report style, and no git or post command.
"""

import contextlib
import io
import os
import re
import shlex
import unittest

from flowbook import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "worker", "SKILL.md")
CEILING = 1000  # words, for every always-loaded skill (decision M2-2)

# Sample values for the placeholders the skill writes in commands.
PLACEHOLDERS = {
    "task": "T1",
    "file": "notes.md",
    "draft": "design-1/comment.md",
    "level": "L3",
    "signal": "unclear_root_cause",
    "target": "change-request-comment",
    "check": "tests",
    "result": "pass",
    "reason": "because",
    "question": "which",
    "option": "this",
    "k": "1",
    "n": "1",
    "text": "kept",
}

# Names the core must never use (AC 4). Lower case; matched as whole words.
FORBIDDEN_NAMES = (
    "github", "gitlab", "bitbucket", "jira", "linear", "herdr", "claude", "tmux", "slack",
    "npm", "yarn", "pip", "cargo", "pytest", "makefile", "gradle", "maven", "mvn", "pull request", "merge request", "pr", "mr",
    "allure", "junit",
)
FORBIDDEN_COMMANDS = re.compile(r"\bgit\s+[a-z]+|\bgh\s+[a-z]+", re.IGNORECASE)


def read_skill():
    with open(SKILL, encoding="utf-8") as f:
        return f.read()


def commands(text):
    """Every `flowbook ...` command: as inline code, or as a line of its own (a code block)."""
    found = re.findall(r"`(flowbook\s[^`\n]+)`", text)
    found += [line.strip() for line in text.splitlines() if line.strip().startswith("flowbook ")]
    return found


def fill(command):
    """Replace `<name>` placeholders with sample values; an unknown name is an error."""
    def one(m):
        name = m.group(1)
        if name not in PLACEHOLDERS:
            raise KeyError(f"unknown placeholder <{name}> in {command!r}")
        return PLACEHOLDERS[name]  # single tokens, so quoting in the skill stays valid
    return re.sub(r"<([a-z_]+)>", one, command)


def parse_problem(command):
    """None if the command parses to a runnable verb; otherwise the parser's message."""
    argv = shlex.split(fill(command))[1:]
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            args = cli.build_parser().parse_args(argv)
    except SystemExit:
        return err.getvalue().strip() or "parser exited"
    if not getattr(args, "func", None):
        return "names a verb without a subcommand"
    return None


class Commands(unittest.TestCase):
    def test_skill_names_commands(self):
        self.assertGreaterEqual(len(commands(read_skill())), 5)

    def test_every_command_parses(self):
        for command in commands(read_skill()):
            with self.subTest(command=command):
                self.assertIsNone(parse_problem(command))

    def test_core_commands_are_named(self):
        named = {" ".join(shlex.split(fill(c))[1:3]) for c in commands(read_skill())}
        for needed in ("stage start", "stage done", "stage block", "stage unblock",
                       "record evidence", "record draft", "record raise",
                       "record question", "record note",
                       "task show", "task status", "task cancel"):
            self.assertIn(needed, named)

    def test_no_human_only_command(self):
        for command in commands(read_skill()):
            with self.subTest(command=command):
                self.assertNotEqual(shlex.split(command)[1], "human")

    def test_raise_names_a_level_or_a_signal(self):
        for command in commands(read_skill()):
            if shlex.split(command)[1:3] == ["record", "raise"]:
                with self.subTest(command=command):
                    self.assertRegex(command, r"--to |--signal ")

    def test_checker_catches_a_wrong_command(self):
        self.assertIsNotNone(parse_problem("flowbook stage finish <task>"))
        self.assertIsNotNone(parse_problem("flowbook stage block <task>"))  # --reason missing
        self.assertIsNotNone(parse_problem("flowbook record evidence <task> <file> --colour red"))
        self.assertIsNotNone(parse_problem("flowbook stage"))
        self.assertIsNone(parse_problem("flowbook stage done <task>"))


class BriefAgrees(unittest.TestCase):
    """The skill and the brief give one report format and one rule for paths (T12 H1, H2)."""

    def test_same_report_keys(self):
        from flowbook import brief
        skill = re.findall(r"(?m)^\s+(STATUS|DONE|NEXT): ", read_skill())
        report = re.findall(r"(?m)^\s+([A-Za-z]+): ", brief.REPORT)
        self.assertEqual(skill, ["STATUS", "DONE", "NEXT"])
        self.assertEqual(report, skill)

    def test_brief_names_both_path_bases(self):
        from flowbook import brief
        text = " ".join(brief.default_template().split())
        self.assertIn("`flowbook record evidence` reads its file path from this folder", text)
        self.assertIn("`flowbook record draft` reads its path from the task's staging folder", text)


class Size(unittest.TestCase):
    def test_under_the_word_ceiling(self):
        words = len(read_skill().split())  # same count as `wc -w`
        self.assertLessEqual(words, CEILING, f"{words} words")


class Neutral(unittest.TestCase):
    def test_no_tool_names(self):
        text = read_skill().lower()
        for name in FORBIDDEN_NAMES:
            with self.subTest(name=name):
                self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text))

    def test_no_git_or_post_commands(self):
        self.assertIsNone(FORBIDDEN_COMMANDS.search(read_skill()))

    def test_does_not_tell_the_worker_to_commit_push_or_post(self):
        for line in read_skill().splitlines():
            low = line.lower()
            for verb in ("commit", "push", "post"):
                if re.search(r"\b" + verb + r"\w*", low):
                    with self.subTest(line=line):
                        self.assertRegex(low, r"authority|never|do not|don't|not |draft")


if __name__ == "__main__":
    unittest.main()
