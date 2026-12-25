"""AC3: init is dry-run by default and writes only the files the spec lists."""

import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from flowbook import cli, config

EXPECTED = {
    ".flowbook/config.toml",
    ".flowbook/flows/bug.toml",
    ".flowbook/flows/feature.toml",
    ".flowbook/flows/task.toml",
    ".flowbook/flows/review.toml",
    ".flowbook/records/.gitignore",
}


def run_cli(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def files_under(root):
    return {str(p.relative_to(root)) for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


class Init(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_writes_nothing(self):
        code, out = run_cli("init", "--dir", str(self.root))
        self.assertEqual(0, code)
        self.assertEqual([], list(self.root.iterdir()))
        for rel in EXPECTED:
            self.assertIn(rel, out)
        self.assertIn("dry run", out.lower())

    @unittest.skipIf(shutil.which("git") is None, "git not installed")
    def test_write_creates_only_listed_files(self):
        code, out = run_cli("init", "--dir", str(self.root), "--write")
        self.assertEqual(0, code, out)
        self.assertEqual(EXPECTED, files_under(self.root))
        self.assertTrue((self.root / ".flowbook/records/.git").is_dir())
        ignore = (self.root / ".flowbook/records/.gitignore").read_text().split()
        for entry in (".lock", "*.flowbook-tmp", "usage/"):
            self.assertIn(entry, ignore)

    @unittest.skipIf(shutil.which("git") is None, "git not installed")
    def test_never_overwrites(self):
        (self.root / ".flowbook").mkdir()
        (self.root / ".flowbook/config.toml").write_text("mine\n")
        code, out = run_cli("init", "--dir", str(self.root), "--write")
        self.assertEqual(0, code, out)
        self.assertEqual("mine\n", (self.root / ".flowbook/config.toml").read_text())
        self.assertIn("exists", out)

    @unittest.skipIf(shutil.which("git") is None, "git not installed")
    def test_templates_are_valid_except_skills_waiting_for_t19(self):
        run_cli("init", "--dir", str(self.root), "--write")
        cfg, problems = config.validate_project(self.root)
        errors = {p.code for p in problems if p.severity == "error"}
        self.assertLessEqual(errors, {"skill.missing"}, [str(p) for p in problems])
        missing = {p.where for p in problems if p.code == "skill.missing"}
        self.assertLessEqual(missing, {"flows.review.context", "flows.review.drafts",
                                       "flows.review.post"})      # T19 writes these three
        self.assertEqual({"bug", "feature", "task", "review"}, set(cfg["flows"]))
        warnings = {p.code for p in problems if p.severity == "warning"}
        self.assertNotIn("check.rerun", warnings)
