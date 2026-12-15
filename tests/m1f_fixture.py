"""Shared helper for the M1F tests (not a test module): the valid fixture project as a real git
project with a task, driven through `flowbook.cli.main` with the real config loader."""

import contextlib
import io
import os
import subprocess
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import cli, config, ops  # noqa: E402
from t05_fixtures import GitFixtureCase, git  # noqa: E402


class CliProject(GitFixtureCase):
    def setUp(self):
        super().setUp()
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "init")
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.project)

    def _git_out(self, *args):
        return subprocess.run(["git", "-C", str(self.project), *args], capture_output=True,
                              text=True, check=True).stdout.strip()

    def context(self, actor=h.MANAGER, channel="agent"):
        return ops.Context(root=str(self.project), config=config.load_config(self.project),
                           actor=actor, channel=channel)

    def new_task(self, task="T1", flow="review", level="L2"):
        branch = self._git_out("rev-parse", "--abbrev-ref", "HEAD")
        repos = [{"id": "home", "path": str(self.project), "worktree": str(self.project),
                  "branch": branch, "target": branch, "base": self._git_out("rev-parse", "HEAD")}]
        h.new_task(self.context(), task, repos, level=level, flow=flow)

    def migrate(self, task="T1"):
        """What `flowbook human migrate` writes, without the terminal."""
        c = self.context(h.HUMAN, "tty")
        ops.append(c, task, "task.config_migrated",
                   {"from": ops.load(c, task)["config_version"], "to": c.version, "reason": "r"})

    def drop_levels(self):
        path = self.fb / "config.toml"
        text = path.read_text(encoding="utf-8")
        start, end = text.index("[levels]"), text.index("[authority]")
        text = text[:start] + text[end:]
        start, end = text.index("raise_triggers"), text.index("session =")
        path.write_text(text[:start] + text[end:], encoding="utf-8")

    def cli(self, *argv, actor="worker:fb-w1"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"FLOWBOOK_ACTOR": actor}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()
