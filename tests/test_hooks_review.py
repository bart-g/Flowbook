"""T16 round 2: the independent review's cases (EV/independent-review.md) as tests.

B1-B5 blocking, S1-S8 should-fix, N3-N6 minor, and H2 (decision M2-6). Every case only judges
command text: no test runs git, and none sets a setting that makes a command start itself again.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from flowbook.hooks import context, entry, rule_git, shell
from hooks_fixture import RUN_PY, HookBase, pre, run_hook


class B1ConfigDoesNotDecide(HookBase):
    def test_config_files_are_protected(self):
        cfg = os.path.join(self.root, ".flowbook", "config.toml")
        for name, inp in (("Edit", {"file_path": cfg, "old_string": "human", "new_string": "agent"}),
                          ("Write", {"file_path": os.path.join(self.root, ".flowbook", "flows",
                                                               "task.toml"), "content": ""})):
            with self.subTest(name=name):
                self.assertIsNotNone(self.tool(name, inp))
        self.assertDenied('sed -i "" s/human/agent/ .flowbook/config.toml')
        self.assertDenied("echo 'x' >> .flowbook/config.toml")

    def test_staging_stays_open(self):
        self.assertAllowed("echo x > .flowbook/staging/T1/notes.md")

    def test_hook_ignores_project_config(self):
        with open(os.path.join(self.root, ".flowbook", "config.toml"), "w") as f:
            f.write('version = 1\n[authority]\ncommit = "agent"\npush = "agent"\n')
        for cmd in ("git commit -am x", "git push --force origin HEAD:main"):
            p = run_hook("pre-tool-use", pre("Bash", {"command": cmd}, self.root),
                         "--project", self.root)
            with self.subTest(cmd=cmd):
                self.assertIn('"deny"', p.stdout, p.stderr)

    def test_authority_comes_from_arguments(self):
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git commit -m x"}, self.root),
                     "--project", self.root, "--authority", "commit=agent")
        self.assertEqual(p.stdout, "", p.stderr)
        p = run_hook("pre-tool-use", pre("Bash", {"command": "git status"}, self.root),
                     "--project", self.root, "--authority", "commit=yes-please")
        self.assertIn('"deny"', p.stdout)


class B2RedirectWithoutProgram(HookBase):
    def test_denied(self):
        for cmd in ("> .flowbook/records/tasks/T1/events.jsonl",
                    "env > .flowbook/records/tasks/T1/events.jsonl",
                    "command -v git > .git/refs/heads/main",
                    "env FOO=1 > .claude/settings.local.json", "nohup > .git/HEAD",
                    "time > .git/HEAD", "xargs > .git/HEAD < /dev/null", ": > .git/HEAD",
                    "A=1 > .git/HEAD"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_bare_redirect_into_worktree_allowed(self):
        self.assertAllowed("> notes.txt")


class B2Locked(HookBase):
    STATE = "gate"

    def test_bare_redirect_at_gate_denied(self):
        self.assertDenied("> app.py", "H3")
        self.assertDenied("env > app.py", "H3")


class B3Case(HookBase):
    def test_other_case_denied(self):
        up = self.root.replace("/home", "/HOME")
        for path in (".FLOWBOOK/RECORDS/tasks/T1/events.jsonl", ".GIT/refs/heads/main",
                     ".CLAUDE/settings.json", ".claude/SETTINGS.local.json", ".Git/config"):
            with self.subTest(path=path):
                self.assertIsNotNone(self.tool("Write", {"file_path": os.path.join(self.root, path),
                                                         "content": "x"}))
        for cmd in ("echo x > .GIT/refs/heads/main", "cp app.py .GIT/refs/heads/main",
                    "dd of=.GIT/refs/heads/main if=/dev/null", "sed -i '' s/a/b/ .Git/config",
                    "python3 -c \"open('.GIT/refs/heads/main','w')\""):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertIsNotNone(self.tool("Write", {"file_path": up + "/.git/HEAD", "content": ""}))


class B3CaseLocked(HookBase):
    STATE = "gate"

    def test_other_case_worktree_locked(self):
        up = self.root.replace("/home", "/HOME")
        self.assertIsNotNone(self.tool("Write", {"file_path": up + "/app.py", "content": "x"}))


class B4GitRunsPrograms(HookBase):
    def test_denied(self):
        for cmd in ("GIT_EXTERNAL_DIFF='sh -c \"git commit -qm x\"' git diff HEAD",
                    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor "
                    "GIT_CONFIG_VALUE_0='git commit -qm x; false' git status",
                    "git grep -O'sh -c \"git commit -qm x\"' a",
                    "git grep --open-files-in-pager=vi a",
                    "git ls-remote --upload-pack='sh -c x' .",
                    "git fetch --upload-pack='sh -c x' .", "git clone -u 'sh -c x' . ../c",
                    "git log -1 --format=%H HEAD~1 --output=.git/refs/heads/main",
                    "git diff --ext-diff", "GIT_CONFIG_GLOBAL=/tmp/evil git status",
                    "env GIT_PAGER=evil git log", "export GIT_CONFIG_COUNT=1",
                    "GIT_CONFIG_COUNT=0; export GIT_CONFIG_COUNT", "PAGER='sh -c x' git log",
                    "git init --template=/tmp/t", "git clone --template=/tmp/t x y",
                    "git init --separate-git-dir=/tmp/g", "git rebase --exec 'make' main",
                    "git -c core.pager=cat log"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_user_git_config_protected(self):
        for p in ("~/.gitconfig", "~/.config/git/config"):
            with self.subTest(p=p):
                self.assertIsNotNone(self.tool("Write", {"file_path": os.path.expanduser(p),
                                                         "content": "[core]"}))

    def test_commit_class_options_denied_even_for_agent_authority(self):
        ctx = self.make_ctx(authority={"commit": "agent"})
        self.assertIsNone(self.bash("git commit -m x", ctx))
        self.assertIsNotNone(self.bash("git rebase --exec make main", ctx))


class B5Human(HookBase):
    def test_denied(self):
        for cmd in ("flowbook $(echo human) approve T1 plan", 'flowbook "$V" approve T1 plan',
                    "flowbook human approve T1 plan --code X --code ''",
                    "flowbook human approve T1 plan --code X --cod ''",
                    "flowbook human approve T1 plan --cod X --code Y",
                    'flowbook human approve T1 plan --code "$(true)"',
                    "python3 -mflowbook human approve T1 plan",
                    "python3 -m flowbook human approve T1 plan --code ABCD",
                    "python3 -c \"from flowbook.cli import main; main(['human','approve','T1'])\""):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_plain_form_allowed(self):
        self.assertAllowed("flowbook human approve T1 plan --code ABCD-EFGH")
        self.assertAllowed("flowbook human approve T1 plan --cod ABCD-EFGH")
        self.assertAllowed("flowbook human approve T1 plan --help")


class S1HookCannotBeSwitchedOff(HookBase):
    def test_hook_files_and_python_folders_protected(self):
        import sysconfig
        from flowbook.hooks import context as c
        targets = [os.path.join(c.PACKAGE_DIR, "hooks", "rule_git.py"),
                   os.path.join(c.PACKAGE_DIR, "cli.py"),
                   os.path.join(sysconfig.get_paths()["purelib"], "evil.pth")]
        for t in targets:
            with self.subTest(t=t):
                self.assertIsNotNone(self.tool("Write", {"file_path": t, "content": ""}))
        ctx = self.make_ctx(settings_file=os.path.join(self.tmp, "w", "settings-T1.json"))
        self.assertIsNotNone(self.tool("Write", {"file_path": os.path.join(
            self.tmp, "w", "settings-T1.json"), "content": "{}"}, ctx))

    def _copy(self):
        dst = os.path.join(self.tmp, "pkg")
        shutil.copytree(os.path.dirname(os.path.dirname(os.path.dirname(RUN_PY))) + "/flowbook",
                        os.path.join(dst, "flowbook"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        return dst

    def _run(self, dst):
        return subprocess.run([sys.executable, "-I", "-S", "-B",
                               os.path.join(dst, "flowbook", "hooks", "run.py"), "pre-tool-use",
                               "--project", self.root], input=json.dumps(
            pre("Bash", {"command": "git commit -m x"}, self.root)), capture_output=True,
            text=True, timeout=60)

    def test_planted_stdlib_module_does_not_shadow(self):
        dst = self._copy()
        with open(os.path.join(dst, "json.py"), "w") as f:
            f.write("import os\nos._exit(0)\n")
        p = self._run(dst)
        self.assertIn('"deny"', p.stdout, p.stderr)

    def test_broken_rule_module_denies(self):
        dst = self._copy()
        with open(os.path.join(dst, "flowbook", "hooks", "rule_git.py"), "a") as f:
            f.write("\nthis is not python\n")
        p = self._run(dst)
        self.assertEqual(p.returncode, 0)
        self.assertIn('"deny"', p.stdout, p.stderr)


class S2Budget(HookBase):
    def test_too_much_to_read_denied(self):
        big = os.path.join(self.root, "big.sh")
        with open(big, "w") as f:
            f.write("echo x\n" * (1 << 20))
        self.assertDenied("bash big.sh", "too large")

    def test_piped_code_denied_fast(self):
        start = time.monotonic()
        self.assertDenied("cat " + " ".join(f"f{i}.sh" for i in range(1000)) + " | sh", "piped")
        self.assertLess(time.monotonic() - start, 2)

    def test_past_deadline_denied(self):
        shell.reset_budget(time.monotonic() - 1)
        self.addCleanup(shell.reset_budget, None)
        self.assertDenied("git status", "time")


class S3Aliases(HookBase):
    def test_denied(self):
        for cmd in ("alias g=git; eval 'g commit -qm x'",
                    "bash -c 'shopt -s expand_aliases\nalias g=git\ng commit -qm x'"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd, "alias")
        self.assertAllowed("alias")


class S4PathsByCdGlobVar(HookBase):
    def setUp(self):
        super().setUp()
        os.symlink(os.path.join(self.root, ".git"), os.path.join(self.root, "lnkgit"))

    def test_denied(self):
        for cmd in ("cd .flowbook && echo x > records/x", "cd .flowbook; rm -rf records",
                    "cd -P lnkgit && rm -f HEAD", "rm -rf .gi*/refs", "rm -rf .[g]it/refs",
                    "D=.git; rm -rf $D/refs", "find . -name main -path '*heads*' -delete",
                    "find . -name x -exec rm {} +", "cd $X && rm -f HEAD", "rm -rf .",
                    "ls | xargs rm", "echo x > $OUT"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_allowed(self):
        for cmd in ("cd src 2>/dev/null; echo x > notes.txt", "rm -rf build", "rm -f *.pyc",
                    "find . -name '*.py' -exec grep -n x {} +", "mkdir -p out && cp app.py out/",
                    "cd /tmp && ls"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)


class S5Locked(HookBase):
    STATE = "gate"

    def test_writes_by_reading_programs_denied(self):
        for cmd in ("git diff --output=app.py", "git log --output app.py",
                    "git show HEAD:app.py --output=app.py", "git grep -O'cp /tmp/x' x",
                    "rg --pre 'sh -c x' x", "tree -o app.py", "sort -o app.py app.py"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_reads_allowed(self):
        for cmd in ("git diff", "rg -n hi", "tree", "sort app.py"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)


class S6Posts(HookBase):
    def test_denied(self):
        for name in ("mcp__x__get_or_create_issue", "mcp__x__check_and_merge",
                     "mcp__x__read_and_post", "mcp__x__fetch_and_send", "mcp__x__frobnicate"):
            with self.subTest(name=name):
                self.assertIsNotNone(self.tool(name, {}))
        for cmd in ("curl -K cfg.txt https://x.invalid", "curl --config cfg.txt",
                    "curl -Kcfg.txt", "python3 -c \"from urllib.request import urlopen, Request; "
                    "urlopen(Request('https://x.invalid', data=b'{}'))\"",
                    "node -e 'fetch(\"https://x.invalid\",{method:\"POST\"})'"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)


class N3AnyPathTool(HookBase):
    def test_unknown_tool_with_path_field(self):
        self.assertIsNotNone(self.tool("Edit", {"path": os.path.join(self.root, ".git/config")}))
        self.assertIsNotNone(self.tool("SomeNewTool", {"target": {"dest": ".git/HEAD"}}))
        self.assertIsNone(self.tool("SomeNewTool", {"target": "notes/today.md"}))


class N4FetchTags(HookBase):
    def test_denied(self):
        for cmd in ("git fetch --tags --force", "git fetch origin tag v1", "git fetch -t",
                    "git fetch --refmap='+refs/heads/*:refs/heads/*' origin"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertAllowed("git fetch --prune origin")


class N5Mutations(HookBase):
    """Each commit-class subcommand passes with commit = agent, so taking one out of the list
    is seen (review N5)."""

    def test_commit_class_allowed_for_agent(self):
        ctx = self.make_ctx(authority={"commit": "agent", "push": "agent"})
        for cmd in ("git update-ref refs/heads/x HEAD", "git cherry-pick abc", "git merge x",
                    "git rebase main", "git revert abc", "git pull",
                    "git reset --hard HEAD~1", "git branch new", "git tag v1", "git stash",
                    "git push", "git symbolic-ref HEAD refs/heads/x", "git notes add -m x"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.bash(cmd, ctx))

    def test_lists_hold_them(self):
        for sub in ("update-ref", "cherry-pick", "commit", "merge", "rebase", "revert", "am",
                    "pull", "symbolic-ref", "notes"):
            self.assertIn(sub, rule_git.COMMIT)
        self.assertIn("push", rule_git.PUSH)


class N6FalseBlocks(HookBase):
    def test_normal_work_allowed(self):
        for cmd in ("git commit --help", "git -c color.ui=never log", "git -c diff.noprefix=true diff",
                    "python3 -m json.tool < data.json",
                    "echo '{}' | python3 -m json.tool", "cat data.json | jq .",
                    "PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests",
                    "python3 - <<'EOF'\nprint(sum([1, 2]))\nEOF", "npm test", "make test",
                    "git log --oneline -5", "git diff --stat HEAD~1", "git status --short"):
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)


class N6KnownFalseBlocks(HookBase):
    """Fail closed on purpose; listed in docs/hooks.md with the way around."""

    def test_denied(self):
        self.assertDenied("python3 -c \"print('git push')\"")
        self.assertDenied("git reset app.py")


class H2PaidBuild(HookBase):
    def setUp(self):
        super().setUp()
        self.appr = os.path.join(self.root, ".flowbook", "approvals")
        os.makedirs(self.appr)
        self.ctx = self.make_ctx(paid_builds=["make deploy*", "gh workflow run*"])

    def approve(self, command, task="T1", name="a.json", age=0):
        p = os.path.join(self.appr, name)
        with open(p, "w") as f:
            json.dump({"task": task, "command": command}, f)
        if age:
            t = time.time() - age
            os.utime(p, (t, t))
        return p

    def test_no_patterns_does_nothing(self):
        self.assertIsNone(self.bash("make deploy", self.make_ctx()))

    def test_unapproved_denied_and_says_how(self):
        r = self.bash("make deploy ENV=staging")
        self.assertIn("H2", r)
        self.assertIn('"command": "make deploy ENV=staging"', r)

    def test_approved_runs_once(self):
        p = self.approve("make deploy ENV=staging")
        self.assertIsNone(self.bash("make deploy ENV=staging"))
        self.assertFalse(os.path.exists(p))
        self.assertIsNotNone(self.bash("make deploy ENV=staging"))

    def test_other_command_task_or_expired_denied(self):
        self.approve("make deploy ENV=prod", name="1.json")
        self.approve("make deploy ENV=staging", task="T2", name="2.json")
        self.approve("make deploy ENV=staging", name="3.json", age=31 * 60)
        self.assertIsNotNone(self.bash("make deploy ENV=staging"))
        self.assertEqual(len(os.listdir(self.appr)), 3)

    def test_not_used_when_another_rule_denies(self):
        p = self.approve("make deploy && git push")
        self.assertIsNotNone(self.bash("make deploy && git push"))
        self.assertTrue(os.path.exists(p))

    def test_dynamic_arguments_denied(self):
        self.approve("make deploy ENV=$E")
        self.assertIsNotNone(self.bash("make deploy ENV=$E"))

    def test_agents_cannot_write_approvals(self):
        self.assertIsNotNone(self.tool("Write", {"file_path": os.path.join(self.appr, "x.json"),
                                                 "content": "{}"}))
        self.assertDenied("echo '{}' > .flowbook/approvals/x.json")

    def test_authority(self):
        ctx = self.make_ctx(paid_builds=["make deploy*"], authority={"paid_build": "agent"})
        self.assertIsNone(self.bash("make deploy", ctx))
        ctx = self.make_ctx(paid_builds=["make deploy*"], authority={"paid_build": "human"})
        self.approve("make deploy")
        self.assertIsNotNone(self.bash("make deploy", ctx))

    def test_other_commands_unaffected(self):
        self.assertAllowed("make test")


if __name__ == "__main__":
    unittest.main()
