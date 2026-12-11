"""T11 AC2, AC4, AC5, AC6, AC7: `flowbook stage start` prints the brief; printing it again
writes nothing; a broken override refuses before any event; the brief is tool neutral."""

import argparse
import ast
import contextlib
import copy
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import brief_fixture as fx  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import brief, ops, project  # noqa: E402
from flowbook.verbs import stage as stage_verb  # noqa: E402


def parser():
    p = argparse.ArgumentParser(prog="flowbook")
    sub = p.add_subparsers(dest="verb", required=True)
    stage_verb.register(sub)
    return p


def tree(path):
    """Every file under path with its bytes, so a test can see any change."""
    out = {}
    for dirpath, _, files in os.walk(path):
        for name in files:
            p = os.path.join(dirpath, name)
            with open(p, "rb") as f:
                out[os.path.relpath(p, path)] = f.read()
    return out


class StageStart(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        patcher = mock.patch.object(project, "load_project",
                                    lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        h.new_task(self.m, "T1", self.repos)
        self.records = os.path.join(self.root, ".flowbook", "records")
        self.staging = os.path.join(self.root, ".flowbook", "staging")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def cli(self, *argv, actor="worker:fb-w1"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"FLOWBOOK_ACTOR": actor}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            args = parser().parse_args(list(argv))
            code = args.func(args)
        return code, out.getvalue(), err.getvalue()

    def everything(self):
        head = h.git(self.records, "rev-parse", "HEAD").stdout
        return (tree(self.records), tree(self.staging) if os.path.isdir(self.staging) else {},
                head, ops.load(self.m, "T1"))

    def test_start_prints_the_brief(self):
        code, out, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 0, err)
        self.assertIn("# Brief: T1 — Example\n", out)
        self.assertRegex(out, r"(?m)^Stage: task · understand \(stage 1 of 6\)$")
        self.assertIn(h.staging_dir(self.root, self.cfg, "T1", "understand", 1) + "/\n", out)
        self.assertIn(brief.for_task(self.w, "T1"), out)

    def test_again_changes_nothing(self):
        code, first, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 0, err)
        before = self.everything()
        for _ in range(2):
            code, out, err = self.cli("stage", "start", "T1", "--again")
            self.assertEqual(code, 0, err)
            self.assertIn(out, first)
            self.assertTrue(out.startswith("# Brief: T1"))
        self.assertEqual(self.everything(), before)

    def test_again_while_blocked(self):
        self.cli("stage", "start", "T1")
        ops.append(self.w, "T1", "question.asked",
                   {"n": 1, "text": "Which file?", "options": [], "recommendation": ""})
        ops.stage_block(self.w, "T1", reason="need an answer", questions=[1])
        before = self.everything()
        code, out, err = self.cli("stage", "start", "T1", "--again")
        self.assertEqual(code, 0, err)
        self.assertIn("Attempt: 1", out)
        self.assertEqual(self.everything(), before)

    def test_again_refused_when_nothing_runs(self):
        before = self.everything()
        code, out, err = self.cli("stage", "start", "T1", "--again")
        self.assertEqual(code, 2)
        self.assertIn("no stage attempt is running", err)
        self.assertEqual(out, "")
        self.assertEqual(self.everything(), before)

    def test_broken_override_refuses_before_any_event(self):
        path = os.path.join(self.root, brief.OVERRIDE)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("${task}\n")
        before = self.everything()
        code, out, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 1)
        self.assertIn("brief.template_broken", err)
        self.assertEqual(self.everything(), before)
        self.assertEqual(ops.load(self.m, "T1")["state"], "ready")

    def test_project_override_is_used_by_stage_start(self):
        path = os.path.join(self.root, brief.OVERRIDE)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("OUR BRIEF\n" + "".join("${" + n + "}\n" for n in brief.FIELDS))
        code, out, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 0, err)
        self.assertIn("OUR BRIEF\n", out)

    def test_brief_is_read_from_the_pinned_snapshot(self):
        """A later config change does not change the brief of a running attempt (§11.1)."""
        self.cli("stage", "start", "T1")
        changed = copy.deepcopy(self.cfg)
        changed["flows"]["task"]["stages"][0]["skill"] = "skills/other/SKILL.md"
        text = brief.for_task(h.ctx(self.root, changed, h.WORKER), "T1")
        self.assertIn("skills/understand/SKILL.md", text)
        self.assertNotIn("skills/other", text)


FORBIDDEN = (
    # trackers
    "jira", "linear", "youtrack", "trello", "asana", "redmine", "issue tracker",
    # code hosts and their words
    "github", "gitlab", "bitbucket", "gitea", "pull request", "merge request", "pr ", " mr ",
    # build tools
    "npm", "yarn", "pnpm", "pytest", "unittest", "make ", "gradle", "maven", "cargo", "bazel",
    "jenkins", "circleci", "ci job",
    # report styles
    "html", "pdf", "dark mode", "slack",
)


class Neutral(unittest.TestCase):
    def test_default_template_and_brief_name_no_tool(self):
        st, cfg = fx.state()
        for label, text in (("template", brief.default_template()),
                            ("brief", brief.render(st, cfg))):
            low = text.lower()
            for word in FORBIDDEN:
                self.assertNotIn(word, low, f"{label} names {word!r}")

    def test_pack_words_come_from_the_config(self):
        cfg = copy.deepcopy(fx.CONFIG)
        cfg["flows"]["feature"]["gates"]["ship"]["label"] = "Merge request"
        st, cfg = fx.state(cfg)
        self.assertIn('ship ("Merge request")', brief.render(st, cfg))


class StdlibOnly(unittest.TestCase):
    def test_brief_imports_only_the_standard_library(self):
        with open(brief.__file__, encoding="utf-8") as f:
            mod = ast.parse(f.read())
        for node in ast.walk(mod):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:          # relative: inside flowbook
                    continue
                names = [node.module]
            else:
                continue
            for n in names:
                top = n.split(".")[0]
                self.assertTrue(top in sys.stdlib_module_names or top == "flowbook", n)

    def test_default_template_found_from_another_cwd(self):
        """The default template is found next to the module, not from the cwd."""
        code = ("import sys; sys.path.insert(0, %r); from flowbook import brief; "
                "brief.check_template(brief.default_template(), 'default'); print('ok')"
                % os.path.dirname(os.path.dirname(os.path.abspath(brief.__file__))))
        out = subprocess.run([sys.executable, "-c", code], cwd="/", capture_output=True,
                             text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(out.stdout.strip(), "ok", out.stderr)


if __name__ == "__main__":
    unittest.main()
