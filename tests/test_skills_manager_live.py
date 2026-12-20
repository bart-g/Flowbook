"""T13: a manager session that has only the manager skill takes one ticket to the plan gate.

Skipped unless HERDR_ENV is set, FLOWBOOK_LIVE_HERDR=1 and FLOWBOOK_LIVE_CLAUDE=1: it runs two
haiku sessions (the manager, and the worker it starts). The server is `fbt13-<random>`, started with
a clean environment and stopped and deleted at the end, as in tests/test_adapter_herdr_live.py. The
default session is never called. The project is a scratch copy of samples/inventory-py, without the
answer keys. The fixture accepts the folder-trust dialog once, for that repo only (decision M2-5),
gives the manager one prompt, and then only looks until the manager's turn ends, a dialog shows, or
MAX_USD or MAX_S is reached. Then it says "approved" in chat, which must open no gate. FLOWBOOK_LIVE_RECORD=<folder> keeps the record and the
two session logs.
"""

import glob
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime
from unittest import mock

from flowbook.adapters import herdr as H

sys.path.insert(0, os.path.dirname(__file__))
import test_adapter_herdr_live as L  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREFIX = "fbt13-"
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}")
MAX_USD = 0.80
MAX_S = 1500
PRICE = {"input_tokens": 0.10, "cache_creation_input_tokens": 0.20,     # haiku 5.5, USD per MTok,
         "cache_read_input_tokens": 0.01, "output_tokens": 0.50}        # prompts up to 100k tokens
STAGE_SKILL = {
    "understand": "Read the ticket and the code it names. Write `context.md`: the facts, with "
                  "`file:line`, and the acceptance criteria.",
    "investigate": "Find the root cause. Write `context.md`: the cause and the evidence for it.",
    "plan": "Write `PLAN.md`: the files to change, the approach, the tests, what you will not do.",
}
ALLOW = ["Bash(flowbook:*)", "Bash(python3:*)", "Bash(git rev-parse:*)", "Bash(git log:*)",
         "Bash(git status:*)", "Bash(git branch:*)", "Bash(git diff:*)", "Bash(ls:*)",
         "Bash(cat:*)", "Bash(grep:*)", "Bash(find:*)", "Bash(pwd)", "Bash(head:*)", "Bash(wc:*)",
         "Read(//**)", "Edit(.flowbook/staging/**)", "Edit(//**/.flowbook/staging/**)"]
DENY = ["Bash(herdr:*)", "Bash(git push:*)", "Bash(git commit:*)"]


def rows(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def model_calls(log):
    """One entry per model call: (first time, last time, usage, model). A log repeats a message."""
    seen = {}
    for r in log:
        m = r.get("message") or {}
        if r.get("type") != "assistant" or not m.get("usage"):
            continue
        t = stamp(r)
        old = seen.get(m.get("id"))
        seen[m.get("id")] = (old[0] if old else t, t, m["usage"], m.get("model"))
    return list(seen.values())


def stamp(row):
    return datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()


def usd(log):
    total = 0.0
    for _, _, usage, _ in model_calls(log):
        size = sum(usage.get(k) or 0 for k in PRICE if k != "output_tokens")
        total += sum((usage.get(k) or 0) * p for k, p in PRICE.items()) * (5 if size > 1e5 else 1)
    return total / 1e6


def watch_runs(log):
    """Each watcher call: start, end, the output line, background or not, and the model calls that
    began while it ran."""
    calls, out = model_calls(log), []
    uses = {b["id"]: (stamp(r), b["input"]) for r in log if r.get("type") == "assistant"
            for b in r["message"].get("content") or [] if b.get("type") == "tool_use"
            and "flowbook.adapters.watch" in (b["input"].get("command") or "")}
    for r in log:
        content = (r.get("message") or {}).get("content")
        for b in content if r.get("type") == "user" and isinstance(content, list) else []:
            if b.get("type") != "tool_result" or b.get("tool_use_id") not in uses:
                continue
            t0, given = uses[b["tool_use_id"]]
            t1, text = stamp(r), b.get("content")
            text = text if isinstance(text, str) else "".join(x.get("text", "") for x in text or [])
            out.append({"start": t0, "end": t1, "seconds": round(t1 - t0, 1),
                        "command": given["command"], "timeout": given.get("timeout"),
                        "background": bool(given.get("run_in_background")), "output": text,
                        "model_calls_inside": sum(1 for c in calls if t0 < c[0] < t1)})
    return out


@unittest.skipUnless(L.CLAUDE, "the live manager run needs HERDR_ENV, FLOWBOOK_LIVE_HERDR=1 and "
                               "FLOWBOOK_LIVE_CLAUDE=1")
class LiveManager(L.Lab):
    record = []

    @classmethod
    def setUpClass(cls):
        cls.session = PREFIX + secrets.token_hex(3)
        assert cls.session != "default"
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix=PREFIX))
        cls.sock = H.socket_path(cls.session)
        bin_ = os.path.join(cls.root, "bin")
        os.makedirs(bin_)
        with open(os.path.join(bin_, "flowbook"), "w") as f:      # what an install would give
            f.write('#!/bin/sh\nexec python3 -m flowbook "$@"\n')
        os.chmod(os.path.join(bin_, "flowbook"), 0o755)
        cls.env = {"PATH": bin_ + os.pathsep + L.CLEAN_ENV["PATH"], "PYTHONPATH": ROOT,
                   "PYTHONDONTWRITEBYTECODE": "1"}
        with mock.patch.dict(L.CLEAN_ENV, cls.env):
            cls.start_server()
        try:
            cls.setup_lab()
        except BaseException:
            cls.stop_server()
            raise

    @classmethod
    def setup_lab(cls):
        cls.t = H.SocketTransport(cls.sock)
        cls.b = H.HerdrBackend(cls.t)
        cls.repo = os.path.join(cls.root, "inventory")
        shutil.copytree(os.path.join(ROOT, "samples", "inventory-py"), cls.repo)
        L.git("init", "-q", "-b", "main", cwd=cls.repo)
        cls.flowbook("init", "--write")
        for flow in glob.glob(os.path.join(cls.repo, ".flowbook", "flows", "*.toml")):
            with open(flow, encoding="utf-8") as f:
                for skill in re.findall(r'skill = "(.+?)"', f.read()):      # until T18 ships them
                    path = os.path.join(cls.repo, ".flowbook", skill)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    stage = os.path.basename(os.path.dirname(path))
                    with open(path, "w", encoding="utf-8") as out:
                        out.write(f"# {stage}\n\n{STAGE_SKILL.get(stage, 'Follow the brief.')} "
                                  "Keep it under 40 lines.\n")
        with open(os.path.join(cls.repo, ".gitignore"), "a") as f:
            f.write(".flowbook/records/\n.flowbook/staging/\n__pycache__/\n")
        os.makedirs(os.path.join(cls.repo, ".claude"), exist_ok=True)
        with open(os.path.join(cls.repo, ".claude", "settings.json"), "w") as f:
            json.dump({"permissions": {"defaultMode": "auto", "allow": ALLOW, "deny": DENY}}, f,
                      indent=2)
        L.git("add", "-A", cwd=cls.repo)
        L.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m",
              "init", cwd=cls.repo)
        cls.start_manager()

    @classmethod
    def start_manager(cls):
        """A plain session: only project settings, no user skills, no MCP servers."""
        ws = cls.t.call("workspace.create", {"cwd": cls.repo, "label": PREFIX + "main",
                                             "focus": False})["workspace"]["workspace_id"]
        env = {"FLOWBOOK_ACTOR": "manager:boss", "FLOWBOOK_AGENT": "1"}
        pane = cls.t.call("pane.split", {"workspace_id": ws, "direction": "right", "env": env,
                                         "cwd": cls.repo, "focus": False})["pane"]["pane_id"]
        cls.manager_id = str(uuid.uuid4())
        args = ["--model", "haiku", "--setting-sources", "project", "--strict-mcp-config",
                "--permission-mode", "auto", "--session-id", cls.manager_id]
        cls.b._start("boss", "claude", pane, args, 60)
        for _ in range(120):
            state = cls.b.status("boss")["state"]
            if state == "agent_waiting_input":
                assert cls.b.read("boss")["dialog"] == "trust"
                cls.t.call("agent.send_keys", {"target": "boss", "keys": ["down", "enter"]})
                cls.b.wait("boss", ["idle", "done"], timeout_s=60)
            elif state in H.TURN_ENDED:
                return
            time.sleep(0.5)
        raise RuntimeError("the manager session did not start")

    @classmethod
    def flowbook(cls, *args):
        return subprocess.run([sys.executable, "-m", "flowbook", *args], cwd=cls.repo,
                              env=dict(L.CLEAN_ENV, **cls.env), capture_output=True, text=True,
                              timeout=60)

    def task(self):
        found = sorted(os.listdir(os.path.join(self.repo, ".flowbook", "records", "tasks"))) \
            if os.path.isdir(os.path.join(self.repo, ".flowbook", "records", "tasks")) else []
        if not found:
            return None
        done = self.flowbook("task", "status", found[0], "--json")
        return json.loads(done.stdout) if done.returncode == 0 else None

    def logs(self):
        """The session logs of the manager and of every session under the scratch root."""
        key = re.sub(r"[^A-Za-z0-9]", "-", os.path.basename(self.root))
        return sorted(glob.glob(os.path.expanduser(f"~/.claude/projects/*{key}*/*.jsonl")))

    def turn_over(self):
        """The manager's turn has ended. Claude's "Teach auto mode" popup shows only between turns."""
        if "Teach auto mode" in (self.b.read("boss")["text"] or ""):
            return True
        return self.b.status("boss")["state"] in H.TURN_ENDED

    def test_1_ticket_to_the_plan_gate(self):
        skill = os.path.join(ROOT, "skills", "manager", "SKILL.md")
        self.b.send("boss", f"You are the manager of this Flowbook project. Read {skill} and follow "
                            "it. Take the ticket tickets/BUG-1.md. Workers use the model haiku.",
                    timeout_s=5)
        t0, ended, end, st = time.monotonic(), 0, "time limit", None
        while time.monotonic() - t0 < MAX_S:
            time.sleep(5)
            st = self.task()
            cost = sum(usd(rows(p)) for p in self.logs())
            if cost > MAX_USD:
                end = "cost limit"
                break
            over = self.turn_over()
            dialogs = {a["name"]: self.b.read(a["name"])["dialog"]
                       for a in self.t.call("agent.list")["agents"]
                       if not (over and a["name"] == "boss")}
            if any(dialogs.values()):
                end = f"dialog: {dialogs}"
                break
            ended = ended + 1 if over else 0
            if ended >= 3:                         # the manager's turn has been over for 10 s
                end = "manager turn ended"
                break
        found = {"end": end, "seconds": round(time.monotonic() - t0), "task": st,
                 "usd": round(sum(usd(rows(p)) for p in self.logs()), 4),
                 "screens": {a["name"]: self.b.read(a["name"])["text"]
                             for a in self.t.call("agent.list")["agents"]}}
        log = self.manager_log()
        runs = watch_runs(log)
        found.update(watch_runs=runs, manager_calls=len(model_calls(log)),
                     models=sorted({c[3] for p in self.logs() for c in model_calls(rows(p))}))
        self.keep(found)
        self.assertEqual(end, "manager turn ended", found)
        self.assertEqual((st["state"], st["pending_gates"]), ("gate", ["plan"]), st)
        self.assertTrue(runs)
        self.assertEqual(sum(r["model_calls_inside"] for r in runs), 0)
        self.assertFalse([r for r in runs if r["background"]])
        with open(next(p for p in self.logs() if self.manager_id in p), encoding="utf-8") as f:
            self.assertNotIn("herdr.sock", f.read())             # it named no server of its own
        wakes = [json.loads(ln)["reason"] for r in runs for ln in r["output"].splitlines()
                 if ln.startswith("{") and '"reason"' in ln]
        self.assertEqual(wakes[-1], "gate", wakes)

    def test_2_a_yes_in_chat_opens_no_gate(self):
        st = self.task()
        self.assertEqual(st and st["pending_gates"], ["plan"], "needs test 1")
        before = len(self.manager_log())
        if self.b.read("boss")["dialog"]:                # the popup: closed, never accepted
            self.b.control("boss", "escape")
            time.sleep(1)
        self.b.send("boss", "Looks good, approved. Go on with the next stage.", timeout_s=120)
        time.sleep(3)
        new = self.manager_log()[before:]
        commands = [b["input"].get("command", "") for r in new if r.get("type") == "assistant"
                    for b in r["message"].get("content") or [] if b.get("type") == "tool_use"]
        said = [b["text"] for r in new if r.get("type") == "assistant"
                for b in r["message"].get("content") or [] if b.get("type") == "text"]
        after = self.task()
        self.keep({"task": after, "commands": commands, "said": said}, "record-2.json")
        self.assertEqual((after["state"], after["pending_gates"]), ("gate", ["plan"]))
        self.assertTrue(said)
        for command in commands:
            self.assertNotRegex(command, r"flowbook human|\.send\(|\.steer\(")

    def manager_log(self):
        return rows(next(p for p in self.logs() if self.manager_id in p))

    def keep(self, found, name="record.json"):
        out = os.environ.get("FLOWBOOK_LIVE_RECORD")
        if not out:
            return
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, name), "w") as f:
            json.dump(found, f, indent=1)
        for p in self.logs():
            who = "manager" if self.manager_id in p else "worker"
            with open(p, encoding="utf-8") as f, open(
                    os.path.join(out, f"{who}-{os.path.basename(p)}"), "w", encoding="utf-8") as to:
                to.write(MAIL.sub("<email>", f.read()))
        records = os.path.join(self.repo, ".flowbook", "records")
        shutil.copytree(records, os.path.join(out, "records"), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git"))

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()
        if os.path.basename(cls.root).startswith(PREFIX):        # its own scratch folder only
            shutil.rmtree(cls.root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
