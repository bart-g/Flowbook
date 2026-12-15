"""Shared helpers for the T07 tests (not a test module): a fake terminal, a notify adapter in a
temp folder, and a base class that runs `flowbook human` and `flowbook record` in process."""

import contextlib
import copy
import io
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops, project  # noqa: E402

CODE_RE = re.compile(r"\b([A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4})\b")

NOTIFY_SRC = '''"""A test notify adapter: appends each message to a file outside the repo."""
OUT = {out!r}


def target_id():
    return "bart-phone"


def send(message):
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(message + "\\n=====\\n")
'''


class FakeTerminal:
    """Stands in for /dev/tty. `answer` is "echo" (type the challenge back), None (time out),
    a string (typed as is), or a callable(challenge) -> str."""

    def __init__(self, answer="echo"):
        self.answer, self.written, self.closed = answer, [], False

    def write(self, text):
        self.written.append(text)

    def text(self):
        return "".join(self.written)

    def read_line(self, timeout):
        m = re.findall(r"Type ([A-Z2-9]{6}) to confirm", self.text())
        challenge = m[-1] if m else None
        if self.answer == "echo":
            return challenge
        if callable(self.answer):
            return self.answer(challenge)
        return self.answer

    def close(self):
        self.closed = True


def call(fn, *a):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(*a)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    """A temp project, `project.load_project` patched to it, a task T1 at level `LEVEL`."""

    LEVEL = "L2"
    FLOW = None
    NOTIFY = False

    def config(self):
        return copy.deepcopy(h.EXAMPLE_CONFIG)

    def setUp(self):
        self.p = h.TempProject(self.config())
        self.p.__enter__()
        self.addCleanup(self.p.__exit__, None, None, None)
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.tmp = self.p._tmp.name
        self.notify_out = os.path.join(self.tmp, "notify-out.txt")
        if self.NOTIFY:
            adapter = os.path.join(self.tmp, "notify_adapter.py")
            with open(adapter, "w") as f:
                f.write(NOTIFY_SRC.format(out=self.notify_out))
            self.cfg.setdefault("pack", {})["notify"] = adapter
        patcher = mock.patch.object(project, "load_project", lambda cwd=None: (self.root, self.cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for k in ("FLOWBOOK_ACTOR", "FLOWBOOK_AGENT"):
            os.environ.pop(k, None)
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        if self.LEVEL is not False:
            flow = self.FLOW or next(iter(self.cfg["flows"]))
            h.new_task(self.m, "T1", self.repos, level=self.LEVEL, flow=flow)

    # ------------------------------------------------------------ running the CLI

    def cli(self, argv, actor=None, env=None):
        from flowbook import cli
        extra = dict(env or {})
        if actor:
            extra["FLOWBOOK_ACTOR"] = actor
        with mock.patch.dict(os.environ, extra, clear=False):
            return call(cli.main, list(argv))

    def human(self, *argv, term=None, code=None, actor=None, env=None, isatty=True):
        """`flowbook human <argv>` with a fake terminal (tty channel) or `--code`."""
        from flowbook import channel
        term = term if term is not None else FakeTerminal()
        self.term = term
        argv = list(argv) + (["--code", code] if code else [])
        with mock.patch.object(channel, "_stdin_is_terminal", lambda: isatty), \
                mock.patch.object(channel, "_open_tty", lambda: term):
            return self.cli(["human", *argv], actor=actor, env=env)

    def request(self, *argv, actor="manager:mgr"):
        """`flowbook record approval <argv>`: the approval request of spec §7.3."""
        return self.cli(["record", "approval", *argv], actor=actor)

    # ------------------------------------------------------------ reading

    def events(self, task="T1"):
        return h.read_events(self.root, task, self.cfg)

    def state(self, task="T1"):
        return ops.load(self.m, task)

    def notified(self):
        if not os.path.exists(self.notify_out):
            return []
        with open(self.notify_out, encoding="utf-8") as f:
            return [m for m in f.read().split("=====\n") if m.strip()]

    def codes(self):
        return [CODE_RE.search(m).group(1) for m in self.notified() if CODE_RE.search(m)]

    def raw_records(self, task="T1"):
        with open(os.path.join(self.root, ".flowbook/records/tasks", task, "events.jsonl")) as f:
            return f.read()

    # ------------------------------------------------------------ moving the task

    def go(self, files=None, checks=None):
        return h.run_stage(self.root, self.cfg, "T1", self.w, files, checks=checks)

    def to_plan_gate(self):
        self.go()                                    # understand
        self.go({"PLAN.md": "the plan"})            # plan -> gate plan (L2, L3)
