"""T16: no agent writes into the records folder outside `flowbook` (spec §2.2), nor into `.git`
(a ref move by file write) or Claude Code settings files (which could switch the hooks off).
Reads stay allowed."""

import os
import unittest

from hooks_fixture import HookBase


class RecordsFolder(HookBase):
    def setUp(self):
        super().setUp()
        self.ev = os.path.join(self.root, ".flowbook", "records", "tasks", "T1", "events.jsonl")
        with open(self.ev, "w") as f:
            f.write("{}\n")

    def test_edit_tools_denied(self):
        for name, inp in (("Write", {"file_path": self.ev, "content": "x"}),
                          ("Edit", {"file_path": self.ev, "old_string": "{}", "new_string": "[]"}),
                          ("MultiEdit", {"file_path": self.ev, "edits": []}),
                          ("NotebookEdit", {"notebook_path": os.path.join(
                              self.root, ".flowbook/records/x.ipynb"), "new_source": ""}),
                          ("Write", {"file_path": os.path.join(
                              self.root, "sub", "..", ".flowbook", "records", "board.md"),
                              "content": "x"})):
            with self.subTest(name=name, path=inp):
                r = self.tool(name, inp)
                self.assertIsNotNone(r)
                self.assertIn("records", r)

    def test_edit_tool_via_link_denied(self):
        link = os.path.join(self.root, "rec")
        os.symlink(os.path.join(self.root, ".flowbook", "records"), link)
        self.assertIsNotNone(self.tool("Write", {"file_path": link + "/tasks/T1/x", "content": ""}))

    def test_nearest_allowed_edit_in_worktree_and_staging(self):
        self.assertIsNone(self.tool("Edit", {"file_path": os.path.join(self.root, "app.py"),
                                             "old_string": "hi", "new_string": "yo"}))
        self.assertIsNone(self.tool("Write", {"file_path": os.path.join(
            self.root, ".flowbook", "staging", "T1", "plan-1", "PLAN.md"), "content": "x"}))

    def test_read_allowed(self):
        self.assertIsNone(self.tool("Read", {"file_path": self.ev}))
        self.assertAllowed("cat .flowbook/records/tasks/T1/events.jsonl")
        self.assertAllowed(f"tail -n 3 {self.ev}")
        self.assertAllowed("grep -c seq .flowbook/records/tasks/T1/events.jsonl")
        self.assertAllowed("ls -la .flowbook/records/tasks")
        self.assertAllowed("git -C .flowbook/records log --oneline")
        self.assertAllowed("find .flowbook/records -name '*.md'")
        self.assertAllowed("jq . .flowbook/records/tasks/T1/events.jsonl")

    def test_shell_writes_denied(self):
        for cmd in ("echo x >> .flowbook/records/tasks/T1/events.jsonl",
                    f"echo x > {self.ev}", "printf x 1> .flowbook/records/board.md",
                    "tee -a .flowbook/records/tasks/T1/events.jsonl < /dev/null",
                    "sed -i '' 's/a/b/' .flowbook/records/tasks/T1/events.jsonl",
                    "rm -rf .flowbook/records/tasks/T1", "cp x .flowbook/records/tasks/T1/",
                    "mv .flowbook/records/board.md /tmp/", "touch .flowbook/records/x",
                    "truncate -s 0 .flowbook/records/tasks/T1/events.jsonl",
                    "git -C .flowbook/records commit -am x",
                    "git -C .flowbook/records reset --hard HEAD~1",
                    "cd .flowbook/records && git add -A",
                    "find .flowbook/records -name x -delete",
                    "python3 -c \"open('.flowbook/records/tasks/T1/events.jsonl','a')\"",
                    "dd of=.flowbook/records/x if=/dev/null"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_flowbook_writes_records_allowed(self):
        self.assertAllowed("flowbook record note T1 'a note'")
        self.assertAllowed("flowbook render board")


class GitAndSettings(HookBase):
    def test_git_dir_writes_denied(self):
        head = os.path.join(self.root, ".git", "refs", "heads", "main")
        self.assertIsNotNone(self.tool("Write", {"file_path": head, "content": "0" * 40}))
        self.assertDenied("echo 0000 > .git/refs/heads/main")
        self.assertDenied("cp x .git/hooks/pre-commit")
        self.assertDenied("rm .git/index.lock")

    def test_git_dir_reads_and_gitignore_allowed(self):
        self.assertAllowed("cat .git/HEAD")
        self.assertIsNone(self.tool("Edit", {"file_path": os.path.join(self.root, ".gitignore"),
                                             "old_string": "a", "new_string": "b"}))
        self.assertAllowed("echo '*.log' >> .gitignore")

    def test_claude_settings_writes_denied(self):
        for p in (os.path.join(self.root, ".claude", "settings.local.json"),
                  os.path.join(self.root, ".claude", "settings.json"),
                  os.path.expanduser("~/.claude/settings.json")):
            with self.subTest(p=p):
                self.assertIsNotNone(self.tool("Write", {"file_path": p, "content": "{}"}))
        self.assertDenied("echo '{\"disableAllHooks\": true}' > .claude/settings.local.json")

    def test_claude_other_files_allowed(self):
        self.assertIsNone(self.tool("Write", {"file_path": os.path.join(
            self.root, ".claude", "commands", "x.md"), "content": "x"}))


if __name__ == "__main__":
    unittest.main()
