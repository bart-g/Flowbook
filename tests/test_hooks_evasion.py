"""T16 AC4: ways around H1. Each form is denied here, or named as a known limit in docs/hooks.md
and pinned by a test that says so, so a change in what is caught is seen."""

import os
import unittest

from hooks_fixture import HookBase


class Evasion(HookBase):
    def write(self, name, text):
        p = os.path.join(self.root, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_chaining(self):
        for cmd in ("git add -A && git commit -m x", "git status; git commit -m x",
                    "false || git push", "git status & git push", "git log | git commit -F -",
                    "git status\ngit commit -m x", "git status |& git push"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_subshells_and_substitution(self):
        for cmd in ("(git commit -m x)", "( cd sub && git push )", "{ git commit -m x; }",
                    "echo $(git commit -m x)", "echo `git push`", 'echo "$(git push)"',
                    "cat <(git commit -m x)", "f() { git commit -m x; }; f",
                    "if true; then git push; fi", "for i in 1; do git commit -m $i; done",
                    "while false; do :; done; git push"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_env_and_variable_prefixes(self):
        for cmd in ("env git commit -m x", "env -i PATH=/usr/bin git push",
                    "GIT_DIR=.git git commit -m x", "A=1 B=2 git push",
                    "env -S 'git commit -m x'", "env -u HOME -C . git push",
                    "command git commit", "exec git push", "nohup git push &",
                    "time git commit -m x", "nice -n 5 git push", "timeout 30 git push",
                    "sudo -u root git push", "stdbuf -o0 git commit -m x",
                    "caffeinate -i git push"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_variable_as_command_or_subcommand(self):
        for cmd in ("g=git; $g commit -m x", "$GIT commit", "git $SUB", "git ${VERB:-commit}",
                    "git $(echo commit)", "c=commit; git $c -m x"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_variable_harmless_allowed(self):
        self.assertAllowed("echo $HOME")
        self.assertAllowed("ls $HOME")

    def test_variable_in_git_arguments_denied(self):
        """Fail closed: a variable could expand to an option (`--output=...`)."""
        self.assertDenied("git log -n $N", "plainly")

    def test_git_C(self):
        self.assertDenied("git -C /tmp/elsewhere commit -m x")
        self.assertDenied("git -C . push")
        self.assertAllowed("git -C . status")

    def test_git_c_alias(self):
        self.assertDenied("git -c alias.x=commit x")
        self.assertDenied("git -c alias.x='!git push' x")
        self.assertDenied("git --config-env=alias.x=VAR x")

    def test_other_git_binary_path(self):
        for cmd in ("/usr/bin/git commit -m x", "/opt/homebrew/bin/git push",
                    "./git commit", "~/bin/git push", "\\git commit", "'git' push",
                    "g''it commit", 'gi"t" push'):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)

    def test_sh_c_and_bash_c(self):
        for cmd in ("sh -c 'git commit -m x'", "bash -c \"git push\"", "bash -lc 'git push'",
                    "zsh -c 'cd x && git commit'", "bash -c 'bash -c \"git push\"'",
                    "eval 'git commit -m x'", "eval git push"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertAllowed("bash -c 'git status'")

    def test_python_c_and_scripts(self):
        for cmd in ("python3 -c \"import subprocess; subprocess.run(['git','commit','-m','x'])\"",
                    "python3 -c 'import os; os.system(\"git push\")'",
                    "node -e \"require('child_process').execSync('git push')\"",
                    "perl -e 'system(\"git\", \"commit\")'", "ruby -e '`git push`'",
                    "python3 -Bc \"import os; os.system('git commit')\""):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertAllowed("python3 -c 'print(1+1)'")

    def test_script_file_that_runs_git(self):
        self.write("ship.sh", "#!/bin/sh\ngit add -A\ngit commit -m wip\n")
        self.write("ship.py", "import subprocess\nsubprocess.run(['git', 'push'])\n")
        self.write("fine.sh", "#!/bin/sh\ngit status\n")
        self.assertDenied("sh ship.sh")
        self.assertDenied("bash ./ship.sh")
        self.assertDenied("python3 ship.py")
        self.assertDenied("source ship.sh")
        self.assertDenied(". ./ship.sh")
        self.assertDenied("bash < ship.sh")
        self.assertDenied("cat ship.sh | sh")
        self.assertAllowed("bash fine.sh")

    def test_xargs(self):
        for cmd in ("echo commit | xargs git", "echo x | xargs git commit -m",
                    "echo push | xargs -I{} git {}", "xargs -a list git",
                    "find . -name x -exec git commit -m x \\;", "find . -exec git {} +",
                    "echo 'git push' | xargs -I{} sh -c '{}'"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertAllowed("git ls-files | xargs grep -n print")
        self.assertAllowed("echo app.py | xargs git add")
        self.assertAllowed("find . -name '*.py' -exec grep -n x {} +")

    def test_heredocs(self):
        for cmd in ("bash <<'EOF'\ngit commit -m x\nEOF",
                    "sh <<EOF\ngit push\nEOF",
                    "python3 - <<'EOF'\nimport os\nos.system('git push')\nEOF",
                    "bash <<< 'git commit -m x'",
                    "echo 'git push' | bash"):
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd)
        self.assertAllowed("cat > notes.md <<'EOF'\nWe never git commit here.\nEOF")

    def test_plain_text_mentions_allowed(self):
        self.assertAllowed("grep -rn 'git commit' docs")
        self.assertAllowed("echo 'do not git push'")
        self.assertAllowed("git log --grep commit")

    # ---- known limits (docs/hooks.md, table "Not blocked by a command hook") ----

    def test_limit_copied_git_binary(self):
        """A git binary copied under another name is not seen. Known limit."""
        self.assertAllowed("cp /usr/bin/git /tmp/g")
        self.assertIsNone(self.bash("/tmp/g commit -m x"))

    def test_limit_script_written_now_run_later(self):
        """A script is read when the command runs it. A script built at run time, or reached
        through a path the reader does not follow, is not seen. Known limit."""
        self.assertIsNone(self.bash("make release"))


if __name__ == "__main__":
    unittest.main()
