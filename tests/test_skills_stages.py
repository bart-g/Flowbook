"""The stage skills shipped with Flowbook (`flowbook/skills/<stage>/SKILL.md`, task T18).

One file per stage id, shared by every default flow that has the stage. A flow added to `FLOWS`
gets every check here. These tests check, for each stage of each flow:

- the skill resolves in a fresh `flowbook init --write` project, from the package;
- its "Output contract" section names the outputs, checks and `read_only` value of the flow;
- every `flowbook ...` command it names parses with the real parser, and none is human-only;
- it says "use the CLI", and never tells the worker to edit `task.md`, a Version field or records;
- the `review` flow has the rules of decisions M2-18 and M2-23: it never fixes, posts or re-raises;
- it names no tool, points to the worker protocol, and is under 1,000 words (decision M2-2).
"""

import contextlib
import functools
import io
import os
import re
import shlex
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from flowbook import cli, config

sys.path.insert(0, os.path.dirname(__file__))
from test_skills_worker import (  # noqa: E402
    FORBIDDEN_COMMANDS, FORBIDDEN_NAMES, commands, parse_problem)

FLOWS = ("bug", "feature", "task", "review")
CEILING = 1000
SKILLS = config.PACKAGE_DIR / "skills"
TEMPLATES = config.PACKAGE_DIR / "templates" / "flows"


def stages():
    """{stage id: [(flow id, stage definition)]} over FLOWS."""
    out = {}
    for flow in FLOWS:
        for st in tomllib.loads((TEMPLATES / f"{flow}.toml").read_text(encoding="utf-8"))["stages"]:
            out.setdefault(st["id"], []).append((flow, st))
    return out


def read(sid):
    return (SKILLS / sid / "SKILL.md").read_text(encoding="utf-8")


def contract(text):
    """The lines of the "Output contract" section."""
    m = re.search(r"(?ms)^## Output contract\n(.*?)(?=^## |\Z)", text)
    return m.group(1) if m else ""


def per_skill(check):
    """Run `check(self, sid, uses, text)` once per stage, each in its own subTest."""
    @functools.wraps(check)
    def test(self):
        for sid, uses in stages().items():
            with self.subTest(stage=sid):
                check(self, sid, uses, read(sid))
    del test.__wrapped__                             # unittest calls it with self only
    return test


class PerSkill(unittest.TestCase):

    @per_skill
    def test_front_matter_names_the_stage(self, sid, uses, text):
        self.assertRegex(text, rf"\A---\nname: {sid}\ndescription: \S.*\n---\n")

    @per_skill
    def test_outputs_match_every_flow(self, sid, uses, text):
        rows = re.findall(r"(?m)^- `([^`]+)`: (required|optional)( in the `review` flow"
                          r"| in the other flows)?\b", contract(text))
        for flow, st in uses:
            skip = " in the other flows" if flow == "review" else " in the `review` flow"
            named = {path: need for path, need, where in rows if where != skip}
            want = {o["path"]: "required" if o.get("required") else "optional"
                    for o in st.get("outputs", [])}
            self.assertEqual(named, dict(want, **{"handoff.md": "required"}), flow)

    @per_skill
    def test_checks_match_every_flow(self, sid, uses, text):
        named = re.findall(r"(?m)^- check `([^`]+)`: required\b", contract(text))
        for flow, st in uses:
            self.assertEqual(named, st.get("checks", []), flow)
        for check in named:                      # and it says how to record it
            self.assertIn(f"--check {check} ", text)

    @per_skill
    def test_read_only_matches_every_flow(self, sid, uses, text):
        named = re.findall(r"(?m)^- Read only: (yes|no)\b", contract(text))
        for flow, st in uses:
            self.assertEqual(named, ["yes" if st.get("read_only") else "no"], flow)

    @per_skill
    def test_every_command_parses(self, sid, uses, text):
        for command in commands(text):
            self.assertIsNone(parse_problem(command), command)
            self.assertNotEqual(shlex.split(command)[1], "human", command)

    @per_skill
    def test_says_use_the_cli_and_points_to_the_protocol(self, sid, uses, text):
        flat = " ".join(text.split())
        self.assertIn("use the CLI", flat)
        self.assertIn("worker protocol", flat)

    @per_skill
    def test_never_tells_the_worker_to_edit_records(self, sid, uses, text):
        for sentence in re.split(r"(?<=[.])\s", " ".join(text.split())):
            if re.search(r"task\.md|\bVersion\b|events\.jsonl|\bboard\b", sentence):
                self.assertRegex(sentence, r"(?i)\bnever\b", sentence)

    @per_skill
    def test_names_no_tool_and_no_git_command(self, sid, uses, text):
        for name in FORBIDDEN_NAMES:
            self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text.lower()), name)
        self.assertIsNone(FORBIDDEN_COMMANDS.search(text))

    @per_skill
    def test_under_the_word_ceiling(self, sid, uses, text):
        self.assertLess(len(text.split()), CEILING)


class FreshProject(unittest.TestCase):
    def test_check_finds_every_skill_of_these_flows(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["init", "--dir", tmp, "--write"]), 0)
            cfg, problems = config.validate_project(Path(tmp))
            self.assertEqual([str(p) for p in problems], [])
            for flow in FLOWS:
                for st in cfg["flows"][flow]["stages"]:
                    self.assertEqual(config.resolve_skill(tmp, st), SKILLS / st["id"] / "SKILL.md")

    def test_no_skill_without_a_stage(self):
        shipped = {p.parent.name for p in SKILLS.glob("*/SKILL.md")}
        self.assertEqual(shipped - set(stages()), set())


class ReviewFlow(unittest.TestCase):
    def flat(self, sid):
        return " ".join(read(sid).split())

    def test_known_findings_are_numbered_marked_and_not_raised_again(self):     # M2-23
        self.assertIn("K1", read("context"))
        for word in ("known-findings.md", "fixed", "still open", "as new"):
            self.assertIn(word, self.flat("review"))

    def test_drafts_go_to_the_outbox(self):
        self.assertTrue([c for c in commands(read("drafts")) if "record draft" in c])

    def test_a_draft_is_withdrawn_with_the_cli(self):                          # M2-24
        for sid in ("drafts", "post"):
            self.assertTrue([c for c in commands(read(sid)) if "record withdraw" in c], sid)

    def test_post_waits_for_the_human_who_records_it_as_posted(self):
        text = self.flat("post")
        self.assertIn("approved", text)
        self.assertIn("only the human records this", text)
        self.assertIn("`human posted`", text)
        self.assertIn("`--ref`", text)


if __name__ == "__main__":
    unittest.main()
