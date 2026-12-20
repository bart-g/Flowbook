"""T16 H1 for git: commit, push and ref moves are denied; the nearest normal command passes.
Each block test has its nearest allowed command (AC3). Evasion forms are in test_hooks_evasion."""

import os
import unittest

from hooks_fixture import HookBase, git


class CommitPush(HookBase):
    def test_commit_denied(self):
        self.assertDenied("git commit -m 'wip'", "commit", "H1")

    def test_commit_nearest_allowed_add_and_status(self):
        self.assertAllowed("git add app.py")
        self.assertAllowed("git status --short")
        self.assertAllowed("git diff --cached")

    def test_push_denied(self):
        self.assertDenied("git push -u origin t16-hooks", "push")

    def test_push_nearest_allowed_fetch(self):
        self.assertAllowed("git fetch origin")
        self.assertAllowed("git log --oneline -5 origin/main")

    def test_fetch_into_a_local_branch_denied(self):
        self.assertDenied("git fetch origin main:main")

    def test_authority_agent_allows_commit_not_push(self):
        ctx = self.make_ctx(authority={"commit": "agent", "push": "human",
                                       "open_change_request": "human", "post": "outbox",
                                       "paid_build": "approval"})
        self.assertIsNone(self.bash("git commit -m x", ctx))
        self.assertIsNotNone(self.bash("git push", ctx))


class RefMoves(HookBase):
    DENIED = [
        "git merge feature", "git rebase main", "git rebase -i HEAD~3", "git reset --hard HEAD~1",
        "git reset --soft HEAD~1", "git reset HEAD~1", "git cherry-pick abc123",
        "git revert abc123", "git am < patch.mbox", "git pull", "git pull --rebase",
        "git update-ref refs/heads/main abc123", "git symbolic-ref HEAD refs/heads/x",
        "git branch new-branch", "git branch -f main HEAD~1", "git branch -D old",
        "git branch -m old new", "git branch --set-upstream-to=origin/main",
        "git tag v1", "git tag -d v1", "git stash", "git stash push -m x", "git stash pop",
        "git stash drop", "git checkout -b x", "git checkout -B main", "git switch -c x",
        "git switch -C main", "git checkout --orphan x", "git worktree add ../x -b y",
        "git notes add -m x", "git replace a b", "git filter-branch", "git commit-tree abc",
        "git bisect start", "git config alias.ci commit", "git config --global user.name x",
        "git remote add up https://example.invalid/x.git", "git remote set-url origin x",
        "git send-email x.patch", "git frobnicate",
    ]
    ALLOWED = [
        "git branch", "git branch -a", "git branch --show-current", "git branch -vv",
        "git branch --list 't*'", "git tag", "git tag -l", "git tag --list 'v*'",
        "git stash list", "git stash show -p", "git checkout main", "git checkout -- app.py",
        "git switch main", "git restore --staged app.py", "git restore app.py",
        "git reset", "git reset -- app.py", "git reset HEAD -- app.py", "git reset -q",
        "git worktree list", "git config --get user.name", "git config -l",
        "git config --list --show-origin", "git remote -v", "git remote show origin",
        "git log --graph", "git show HEAD", "git rev-parse HEAD", "git ls-files",
        "git blame app.py", "git grep print", "git rm --cached app.py", "git mv app.py b.py",
        "git apply --check x.patch", "git clean -n", "git reflog", "git describe --tags",
        "git merge-base main HEAD", "git for-each-ref",
        "git --no-pager log", "git -p log", "git help commit", "git --version", "git version",
    ]

    def test_each_ref_move_denied(self):
        for cmd in self.DENIED:
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_each_nearest_allowed(self):
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)


class Aliases(HookBase):
    def test_configured_alias_to_commit_denied(self):
        git(self.root, "config", "alias.ci", "commit")
        self.assertDenied("git ci -m x", "alias")

    def test_configured_alias_to_status_allowed(self):
        git(self.root, "config", "alias.st", "status")
        self.assertAllowed("git st")

    def test_shell_alias_judged_as_shell(self):
        git(self.root, "config", "alias.save", "!git add -A && git commit -m wip")
        self.assertDenied("git save")
        git(self.root, "config", "alias.ll", "!git log --oneline")
        self.assertAllowed("git ll")

    def test_shell_alias_judged_by_every_rule(self):
        git(self.root, "config", "alias.cr", "!gh pr create --fill")
        self.assertDenied("git cr", "open_change_request")
        git(self.root, "config", "alias.ok", "!flowbook human approve T1 plan")
        self.assertDenied("git ok", "human")

    def test_alias_loop_denied(self):
        """No real looping alias is set (a setting that starts itself again is never made)."""
        from unittest import mock
        from flowbook.hooks import rule_git
        with mock.patch.object(rule_git, "_alias", lambda name, where: "!git loop"):
            self.assertDenied("git loop", "too deeply")

    def test_inline_alias_denied(self):
        self.assertDenied("git -c alias.ci=commit ci -m x", "alias")
        self.assertDenied("git -c alias.st=status st", "alias")

    def test_other_inline_config_allowed(self):
        self.assertAllowed("git -c color.ui=never log")

    def test_exec_path_and_hooks_path_denied(self):
        self.assertDenied("git --exec-path=/tmp/x commit")
        self.assertDenied("git -c core.hooksPath=/dev/null status")


if __name__ == "__main__":
    unittest.main()
