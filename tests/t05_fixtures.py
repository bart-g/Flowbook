"""Shared helpers for the T05 tests (config, check, init, cli)."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "config_valid"


class FixtureCase(unittest.TestCase):
    """Each test gets a fresh copy of the valid fixture project."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "project"
        shutil.copytree(FIXTURE, self.project)
        self.fb = self.project / ".flowbook"

    def tearDown(self):
        self._tmp.cleanup()

    def edit(self, rel, old, new):
        """Replace exactly one occurrence of `old` in a fixture file."""
        path = self.fb / rel
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, f"{old!r} must occur once in {rel}")
        path.write_text(text.replace(old, new), encoding="utf-8")

    def append(self, rel, text):
        path = self.fb / rel
        path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")

    def codes(self, problems, severity=None):
        return [p.code for p in problems if severity is None or p.severity == severity]


GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(cwd, *args):
    """Run git in a scratch folder with no user config."""
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, **GIT_ENV})


class GitFixtureCase(FixtureCase):
    """The fixture as a git project, with a committed records repo (spec C9)."""

    def setUp(self):
        super().setUp()
        if shutil.which("git") is None:
            self.skipTest("git not installed")
        git(self.project, "init", "-q")
        (self.project / ".gitignore").write_text(".flowbook/records/\n.flowbook/staging/\n")
        self.records = self.fb / "records"
        self.records.mkdir()
        (self.records / ".gitignore").write_text(".lock\n*.flowbook-tmp\nusage/\n")
        git(self.records, "init", "-q")
        git(self.records, "add", ".gitignore")
        git(self.records, "commit", "-q", "-m", "init")
