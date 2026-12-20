"""T16 H3: worktree edits are denied while the task is at a gate, shipped or closed (spec §8.8).
Unit tests use a fake status read; one test runs the real `flowbook task status --json`."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from flowbook.hooks import context
from hooks_fixture import GIT_ENV, HookBase, git, pre, run_hook

EDIT = ("Edit", {"old_string": "hi", "new_string": "yo"})


class Locked(HookBase):
    STATE = "gate"

    def edit(self, path=None):
        name, inp = EDIT
        return self.tool(name, dict(inp, file_path=path or os.path.join(self.root, "app.py")))

    def test_edit_tools_denied_at_gate(self):
        r = self.edit()
        self.assertIsNotNone(r)
        self.assertIn("H3", r)
        self.assertIn("gate", r)
        self.assertIsNotNone(self.tool("Write", {"file_path": os.path.join(self.root, "n.py"),
                                                 "content": ""}))

    def test_shell_writes_denied_at_gate(self):
        for cmd in ("echo x > app.py", "sed -i '' s/a/b/ app.py", "rm app.py", "touch new.py",
                    "python3 tools/fix.py", "git checkout -- app.py", "git add app.py",
                    "make", "npm install"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd, "H3")

    def test_nearest_allowed_reads_at_gate(self):
        self.assertIsNone(self.tool("Read", {"file_path": os.path.join(self.root, "app.py")}))
        for cmd in ("cat app.py", "git status", "git diff", "git log -1", "ls", "grep -n hi app.py",
                    "flowbook task status T1 --json", "echo done", "wc -l app.py",
                    "git diff > /dev/null"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)

    def test_staging_and_outside_worktree_allowed(self):
        self.assertIsNone(self.edit(os.path.join(self.root, ".flowbook", "staging", "T1", "x.md")))
        self.assertIsNone(self.edit(os.path.join(self.tmp, "elsewhere.txt")))


class Shipped(Locked):
    STATE = "shipped"


class Closed(Locked):
    STATE = "closed"


class Open(HookBase):
    def test_running_allows_edits_and_writes(self):
        for state in ("running", "ready", "blocked"):
            with self.subTest(state=state):
                self.STATE = state
                self.assertIsNone(self.tool("Edit", {"file_path": os.path.join(self.root, "app.py"),
                                                     "old_string": "a", "new_string": "b"}))
                self.assertAllowed("echo x > app.py")

    def test_status_read_only_when_needed(self):
        self.assertAllowed("git status")
        self.assertEqual(self.status_calls, 0)

    def test_status_read_failure_denies_edits(self):
        self.STATE = RuntimeError("no records")
        r = self.tool("Edit", {"file_path": os.path.join(self.root, "app.py"),
                               "old_string": "a", "new_string": "b"})
        self.assertIsNotNone(r)
        self.assertIn("status", r)

    def test_no_task_means_no_lock(self):
        ctx = self.make_ctx(task=None)
        self.STATE = "gate"
        self.assertIsNone(self.tool("Edit", {"file_path": os.path.join(self.root, "app.py"),
                                             "old_string": "a", "new_string": "b"}, ctx))


class RealStatusRead(unittest.TestCase):
    """The default reader runs `flowbook task status <id> --json` in a real project; the real
    hook program then denies an edit at the plan gate."""

    def test_reads_gate_state_and_locks(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        root = os.path.join(os.path.realpath(tmp), "home")
        os.makedirs(root)
        git(root, "init", "-q", "-b", "main")
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, PYTHONPATH=repo, PYTHONDONTWRITEBYTECODE="1", **GIT_ENV)
        env.pop("FLOWBOOK_ACTOR", None)
        env.pop("FLOWBOOK_AGENT", None)

        def fb(*argv, actor=None):
            e = dict(env, FLOWBOOK_ACTOR=actor) if actor else env
            p = subprocess.run([sys.executable, "-m", "flowbook", *argv], cwd=root, env=e,
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, f"{argv}: {p.stdout}{p.stderr}")
            return p

        fb("init", "--write")
        flows = os.path.join(root, ".flowbook", "flows")
        for name in os.listdir(flows):     # placeholder skills, as demo/g2-demo.sh does
            with open(os.path.join(flows, name)) as f:
                for line in f:
                    if line.startswith("skill = "):
                        skill = os.path.join(root, ".flowbook", line.split('"')[1])
                        os.makedirs(os.path.dirname(skill), exist_ok=True)
                        with open(skill, "w") as out:
                            out.write("Placeholder skill.\n")
        with open(os.path.join(root, "app.py"), "w") as f:
            f.write("x\n")
        with open(os.path.join(root, ".gitignore"), "w") as f:
            f.write(".flowbook/records/\n.flowbook/staging/\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        reader = context.status_reader_for(root)
        with self.assertRaises(Exception):
            reader("T9")                  # no such task: the reader fails, so edits are denied
        base = git(root, "rev-parse", "HEAD").stdout.strip()
        fb("task", "new", "T1", "--title", "t", "--flow", "task", "--goal", "g", "--output", "o",
           "--level", "L2", "--worker", "fb-w1", "--repo",
           f"id=home,path={root},worktree={root},branch=main,target=main,base={base}",
           actor="manager:mgr")
        self.assertEqual(reader("T1")["state"], "ready")
        for stage, out in (("understand", "context.md"), ("plan", "PLAN.md")):
            fb("stage", "start", "T1", actor="worker:fb-w1")
            d = os.path.join(root, ".flowbook", "staging", "T1", f"{stage}-1")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, out), "w") as f:
                f.write("x\n")
            with open(os.path.join(d, "handoff.md"), "w") as f:
                f.write("## Status\ndone\n\n## Done\nx\n\n## Next\ny\n")
            fb("stage", "done", "T1", actor="worker:fb-w1")
        self.assertEqual(reader("T1")["state"], "gate")
        edit = pre("Edit", {"file_path": os.path.join(root, "app.py"), "old_string": "x",
                            "new_string": "y"}, root)
        p = run_hook("pre-tool-use", edit, "--task", "T1", "--project", root,
                     "--worktree", root)
        self.assertIn("H3", p.stdout, p.stderr)
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git status"}, root),
                     "--task", "T1", "--project", root, "--worktree", root)
        self.assertEqual(p.stdout, "", p.stderr)


if __name__ == "__main__":
    unittest.main()
