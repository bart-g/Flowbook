"""Shared fixture for the T16 hook tests (not a test module).

A temp home repo with a records folder, and a hook context built by hand, so no live Claude
session and no real config are needed. Hook inputs have the shape Claude Code sends; the
recorded inputs from a real session are in tests/fixtures/hooks/.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from flowbook.hooks import context, entry  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "hooks")
RUN_PY = os.path.join(os.path.dirname(HERE), "flowbook", "hooks", "run.py")

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

DEFAULT_AUTHORITY = {"commit": "human", "push": "human", "open_change_request": "human",
                     "post": "outbox", "paid_build": "approval"}


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True,
                          env=dict(os.environ, **GIT_ENV))


def pre(tool, tool_input, cwd):
    """A PreToolUse hook input, as Claude Code sends it."""
    return {"session_id": "00000000-0000-4000-8000-000000000016", "transcript_path": "/dev/null",
            "cwd": cwd, "permission_mode": "default", "hook_event_name": "PreToolUse",
            "tool_name": tool, "tool_input": tool_input, "tool_use_id": "toolu_test"}


class HookBase(unittest.TestCase):
    """`self.root` is a git repo (the worktree and main checkout) with `.flowbook/records/`."""

    STATE = "running"           # what the fake status read returns
    AUTHORITY = None

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = os.path.realpath(self._tmp.name)
        self.root = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.root, ".flowbook", "records", "tasks", "T1"))
        os.makedirs(os.path.join(self.root, ".flowbook", "staging", "T1"))
        git(self.root, "init", "-q", "-b", "main")
        with open(os.path.join(self.root, "app.py"), "w") as f:
            f.write("print('hi')\n")
        with open(os.path.join(self.root, ".gitignore"), "w") as f:
            f.write(".flowbook/records/\n.flowbook/staging/\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        self.status_calls = 0
        self.ctx = self.make_ctx()

    def status(self, task):
        self.status_calls += 1
        if isinstance(self.STATE, Exception):
            raise self.STATE
        return {"task": task, "state": self.STATE}

    def make_ctx(self, **kw):
        args = dict(root=self.root, records=os.path.join(self.root, ".flowbook", "records"),
                    staging=os.path.join(self.root, ".flowbook", "staging"),
                    authority=dict(DEFAULT_AUTHORITY, **(self.AUTHORITY or {})), task="T1",
                    worktrees=[self.root], status_reader=self.status)
        args.update(kw)
        return context.HookContext(**args)

    # ------------------------------------------------------------ judging

    def bash(self, command, ctx=None):
        """The deny reason for a Bash call, or None when allowed."""
        return entry.judge(pre("Bash", {"command": command}, self.root), ctx or self.ctx)

    def tool(self, name, tool_input, ctx=None):
        return entry.judge(pre(name, tool_input, self.root), ctx or self.ctx)

    def assertDenied(self, command, *words):
        r = self.bash(command)
        self.assertIsNotNone(r, f"should be denied: {command!r}")
        for w in words:
            self.assertIn(w, r)
        return r

    def assertAllowed(self, command):
        r = self.bash(command)
        self.assertIsNone(r, f"should be allowed: {command!r}, got: {r}")


def run_hook(event_name, payload, *args, env=None):
    """Run the real hook program as Claude Code would: JSON on stdin."""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", RUN_PY, event_name, *args],
                          input=json.dumps(payload), capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})), timeout=60)
    return proc
