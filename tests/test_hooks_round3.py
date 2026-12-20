"""T16 round 3: the second review's findings (EV/independent-review.md, "Round 2") as tests.

Every case only judges text; no test runs git with a setting of its own, and nothing here can
start itself again. Decision M2-9: the hooks stop mistakes and plain attempts.
"""

import io
import json
import os
import subprocess
import sys
import sysconfig
import time
import unittest
from unittest import mock

from flowbook.hooks import entry, shell, stop_status
from hooks_fixture import FIXTURES, HookBase, git, pre

ADAPTER_ARGS = ["pre-tool-use", "--task", "T1"]


class Cases(HookBase):
    def denied(self, *cmds, word=""):
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertDenied(cmd, word)

    def allowed(self, *cmds):
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                self.assertAllowed(cmd)

    def mkdir(self, *parts):
        p = os.path.join(self.root, *parts)
        os.makedirs(p, exist_ok=True)
        return p

    def write(self, rel, text=""):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p


class NB1ContentWriters(Cases):
    def test_denied_where_the_target_holds_a_protected_place(self):
        self.mkdir("stage")
        self.denied("git apply evil.patch", "git apply --index evil.patch",
                    "git apply --cached evil.patch", "cd src; git -C .. apply evil.patch",
                    "patch -p1 < evil.patch", "patch -p1 -i evil.patch", "patch -d . -p1 < e.patch",
                    "tar -xf evil.tar", "tar xzf evil.tgz", "tar --extract --file=evil.tar",
                    "tar -xf evil.tar -C .", "tar -xf evil.tar -C..", "bsdtar -xf evil.tar",
                    "curl -s https://x.invalid/a.tgz | tar xz", "cat a.tar | tar -x",
                    "unzip -o evil.zip", "unzip evil.zip -d .", "cpio -id < evil.cpio",
                    "pax -r < evil.pax", "cp -R stage/. .", "cp -R stage/ .", "cp -a stage/. ./",
                    "cp -R -t . stage/.", "rsync -a stage/ ./", "rsync -a stage/ " + self.root,
                    "ditto stage .", "ditto -xk evil.zip .", "7z x evil.zip",
                    "python3 -m zipfile -e evil.zip .", "python3 -m tarfile -e evil.tar",
                    "find . -name x -exec cp -R {} . \\;")

    def test_denied_when_no_flowbook_folder_exists_yet(self):
        os.rename(os.path.join(self.root, ".flowbook"), os.path.join(self.tmp, "gone"))
        os.rename(os.path.join(self.root, ".git"), os.path.join(self.tmp, "gone.git"))
        self.denied("tar -xf evil.tar")

    def test_denied_when_the_copied_name_is_protected(self):
        self.mkdir("stage", ".flowbook", "approvals")
        self.denied("cp -R stage/.flowbook .", "mv stage/.flowbook .", "cp stage/.git .",
                    "cp -R stage/.f* .", "git mv stage/.flowbook .", "rsync -a stage/.flowbook .")

    def test_absolute_names_in_an_archive_denied(self):
        self.mkdir("vendor")
        self.denied("tar -xPf evil.tar -C vendor", "unzip -: evil.zip -d vendor")

    def test_allowed_into_a_folder_that_holds_none(self):
        self.mkdir("vendor")
        self.mkdir("assets")
        self.mkdir("src")
        self.allowed("tar -xf a.tar -C vendor", "tar xzf a.tgz -C vendor/lib",
                     "cd vendor && tar -xf ../a.tar", "unzip -o a.zip -d vendor",
                     "cp -R assets vendor", "cp -R assets/. vendor/", "cp -R src/assets .",
                     "cp app.py copy.py", "cp app.py .", "rsync -a assets/ vendor/",
                     "ditto assets vendor", "cd src && git apply ../x.patch",
                     "python3 -m zipfile -e a.zip vendor")

    def test_reading_and_packing_allowed(self):
        self.allowed("git apply --check x.patch", "git apply --stat x.patch", "tar -tf a.tar",
                     "tar czf out.tgz src", "unzip -l a.zip", "zip -r out.zip src")

    def test_linked_worktree_may_use_git_apply(self):
        # git itself refuses to write `.git`, and a linked worktree holds no records or approvals
        wt = os.path.join(self.tmp, "wt")
        git(self.root, "worktree", "add", "-q", "--detach", wt)
        ctx = self.make_ctx(worktrees=[wt])
        judge = lambda c: entry.judge(pre("Bash", {"command": c}, wt), ctx)  # noqa: E731
        self.assertIsNone(judge("git apply x.patch"))
        self.assertIsNotNone(judge("git am x.mbox"))
        agent = self.make_ctx(worktrees=[wt], authority={"commit": "agent"})
        self.assertIsNone(entry.judge(pre("Bash", {"command": "git am x.mbox"}, wt), agent))
        self.assertIsNotNone(self.bash("git am x.mbox", agent))
        self.assertIsNotNone(judge("patch -p1 < x.patch"))
        self.assertIsNotNone(judge(f"git -C {self.root} apply x.patch"))


class NB2Spellings(Cases):
    def test_program_position(self):
        self.denied(r"$'\x67it' commit -m x", r"$'\147it' commit -m x", r"$'\u0067it' commit",
                    "$'git' commit -m x", '$"git" commit -m x', "=git commit -m x",
                    "/usr/bin/gi? commit", "/usr/bin/g[i]t commit", "/usr/bin/gi* commit",
                    "time -p git commit -m x", "time -p -- git commit", "- git commit -m x",
                    "{git,commit,-m,x}", "bash -c '{git,commit,-m,x}'", "g{i,}t commit",
                    "g{i..i}t commit")

    def test_hidden_verbs_and_options(self):
        open(os.path.join(self.root, "human"), "w").close()
        self.denied(r"git $'\x63ommit' -m x", 'git $"commit" -m x',
                    r"flowbook $'\x68uman' approve T1 plan", "flowbook hum?n approve T1 plan",
                    "flowbook {human,approve,T1,plan}", "git fetch {origin,--tags}",
                    "curl {-d,x=1} https://x.invalid", "rm -rf .{git,x}/refs")

    def test_substitution_in_heredoc_arithmetic_and_defaults(self):
        self.denied("cat <<EOF\n$(git commit -m x)\nEOF", "cat <<EOF\n`git commit -m x`\nEOF",
                    "cat <<-EOF\n\t$(date)\n\tEOF",
                    "echo $(( $(git commit -m x; echo 1) ))", "echo $((`git push`))",
                    "echo ${unset_x:-$(git commit -m x)}", 'echo "${unset_x:-$(git push)}"',
                    ": ${x:=$(git push)}", "echo ${x:-`git push`}",
                    "echo $((git commit -m x); echo 1)", "cat <<< `git commit -m x`",
                    "echo hi > `git commit -m x`")

    def test_other_places_code_hides(self):
        self.denied("function f { git commit -m x; }; f", "repeat 1 git commit -m x",
                    "trap 'git commit -m x' EXIT", "echo $(case x in x) git commit -m x;; esac)",
                    "case x in x) git commit -m x;; esac", "case x in (x|y) git push;; esac",
                    "x='$(git push)'; echo ${(e)x}", "x='$(git push)'; echo ${x@P}",
                    "time git commit -m x", "time { git commit -m x; }")

    def test_normal_spellings_allowed(self):
        self.allowed("cat <<'EOF'\n$(git commit)\nEOF", 'cat <<"EOF"\n`git push`\nEOF',
                     "cat <<EOF\nhello $USER \\$(not run) \\`nor this\\`\nEOF",
                     "echo $((1 + 2))", "echo ${x:-default}", 'echo "${x:-$y}"', "time make test",
                     "printf $'a\\tb\\n'", "grep -n $'\\t' app.py",
                     "mkdir -p src/{a,b}", "touch f{1..3}.txt", "git add {a,b}.py",
                     "[ -f app.py ] && echo yes", "[[ -f app.py ]] && echo yes",
                     "case $x in *.py) echo py;; *) echo other;; esac",
                     "case $x in\n  a|b) echo 1 ;;\n  *) echo 2 ;;\nesac",
                     "X=$(pwd); echo $X", 'D="$HOME/x"; ls',
                     "function f { echo hi; }; f", "trap 'rm -f tmp.txt' EXIT",
                     "flowbook record note T1 --text \"$(cat <<'EOF'\ndon't (worry 1) fine\nEOF\n)\"")


class NS1Python(Cases):
    def test_the_python_under_the_hook_is_protected(self):
        std = sysconfig.get_paths()["stdlib"]
        for p in (os.path.join(std, "argparse.py"), os.path.join(std, "json", "__init__.py"),
                  os.path.realpath(sys.executable), sys.executable):
            with self.subTest(p=p):
                self.assertIsNotNone(self.tool("Write", {"file_path": p, "content": ""}))
                self.assertDenied(f"cp x {p}")


class NS2StartupFiles(Cases):
    def test_protected(self):
        for p in ("~/.zshenv", "~/.zshrc", "~/.zprofile", "~/.zlogin", "~/.bashrc",
                  "~/.bash_profile", "~/.profile", "~/.ssh/config", "~/.claude.json",
                  "~/Library/LaunchAgents/x.plist"):
            with self.subTest(p=p):
                self.assertIsNotNone(self.tool("Write", {"file_path": os.path.expanduser(p),
                                                         "content": ""}))
                self.assertDenied(f"echo x >> {p}")

    def test_schedulers(self):
        self.denied("crontab cron.txt", "at now + 1 minute < job.txt", "batch < job.txt",
                    "launchctl submit -l x -- /usr/bin/true", "crontab -r")
        self.allowed("crontab -l", "launchctl list")


class NS3GitFolders(Cases):
    def test_outside_the_own_repo_denied(self):
        self.mkdir("evil")
        self.denied("git --git-dir=/tmp/evil --work-tree=. status", "git --git-dir /tmp/evil status",
                    "git --git-dir=evil status", "git --work-tree=../other checkout -- .",
                    "git -C /tmp/evilrepo status", "git -C ../other status",
                    "git -C .. -C other status", "cd $X; git -C sub status", "git --bare status")

    def test_own_repo_allowed(self):
        self.mkdir("src")
        self.allowed("git -C . status", f"git -C {self.root} status", "git -C src status",
                     "git --git-dir=.git status", "git --work-tree=. --git-dir=.git diff",
                     "cd src && git -C .. status")


class NS5Deadline(Cases):
    def run_main(self, rules):
        self.addCleanup(shell.reset_budget, None)
        out = io.StringIO()
        start = time.monotonic()
        with mock.patch.object(entry, "DEADLINE_S", 0.4), \
                mock.patch.object(entry, "PRE_TOOL_RULES", rules):
            entry.main(ADAPTER_ARGS + ["--project", self.root],
                       stdin=io.StringIO(json.dumps(pre("Bash", {"command": "ls"}, self.root))),
                       stdout=out)
        return out.getvalue(), time.monotonic() - start

    def test_a_slow_rule_is_cut_off_and_denied(self):
        def slow(call, ctx):
            end = time.monotonic() + 8
            while time.monotonic() < end:
                pass
        text, took = self.run_main([("slow", slow)])
        self.assertIn('"deny"', text)
        self.assertLess(took, 4)

    def test_a_rule_that_swallows_errors_is_still_denied(self):
        def stubborn(call, ctx):
            end = time.monotonic() + 1
            while time.monotonic() < end:
                try:
                    time.sleep(0.05)
                except Exception:      # noqa: BLE001
                    pass
        text, _ = self.run_main([("stubborn", stubborn)])
        self.assertIn('"deny"', text)

    def test_a_fast_call_passes_and_leaves_no_timer(self):
        import signal
        text, _ = self.run_main([("ok", lambda call, ctx: None)])
        self.assertEqual(text, "")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)


class NS6RenameParent(Cases):
    def test_denied(self):
        self.denied(f"mv {self.root} {self.root}2", "cd .. && mv home home2", "ln -s . up")
        self.mkdir("src")
        self.allowed("mv src lib", "mv app.py main.py", "ln -s src lnk")


class NS7PaidBuild(Cases):
    def setUp(self):
        super().setUp()
        self.ctx = self.make_ctx(paid_builds=["make deploy*", "./deploy.sh*", "gh workflow run*",
                                              "npm run ship"])
        self.write("deploy.sh", "echo deploying\n")

    def test_every_spelling_needs_approval(self):
        self.denied("make deploy", "/usr/bin/make deploy", "gmake deploy", "make -C . deploy",
                    "make ENV=prod deploy", "make -j4 deploy", "make test deploy",
                    "make -f Makefile deploy", "MAKE deploy", "./deploy.sh", "./deploy.sh prod",
                    "deploy.sh", "bash ./deploy.sh", "sh -x deploy.sh prod", "source ./deploy.sh",
                    ". ./deploy.sh", f"{self.root}/deploy.sh", "sh -c 'make deploy'",
                    "nohup make deploy", "npm --silent run ship", word="H2")

    def test_unsure_denied(self):
        self.denied("echo deploy | xargs make", "make $T", "make dep*", "xargs ./deploy.sh < a",
                    "find src -name x -exec make {} \\;", word="H2")

    def test_other_commands_pass(self):
        self.allowed("make test", "make", "make -C . test ENV=$E", "make -j$(nproc) test",
                     "npm run build", "echo make deploy", "grep -n deploy Makefile",
                     "cat deploy.sh", "gh run list", "bash other.sh deploy")

    def test_approval_still_works_for_another_spelling(self):
        cmd = "make -C . deploy"
        path = self.write(".flowbook/approvals/a.json", json.dumps({"task": "T1", "command": cmd}))
        self.assertAllowed(cmd)
        self.assertFalse(os.path.exists(path))
        self.denied(cmd, word="H2")


class NS8Clean(Cases):
    def test_ignored_files(self):
        self.denied("git clean -fdx", "git clean -fdX", "git clean -x -f", "git clean -nx")
        self.allowed("git clean -n", "git clean -fd src")


class NS9Activate(Cases):
    def setUp(self):
        super().setUp()
        subprocess.run([sys.executable, "-m", "venv", "--without-pip",
                        os.path.join(self.root, ".venv")], check=True, timeout=60,
                       capture_output=True)

    def test_a_real_activate_script_passes(self):
        self.allowed("source .venv/bin/activate", ". .venv/bin/activate && python -m pytest",
                     f"source {self.root}/.venv/bin/activate")

    def test_a_changed_one_is_judged(self):
        with open(os.path.join(self.root, ".venv", "bin", "activate"), "a") as f:
            f.write("\ngit commit -m x\n")
        self.denied("source .venv/bin/activate")

    def test_not_there_yet_says_what_to_do(self):
        self.assertDenied("source venv2/bin/activate", "bin/python")


class NS10BareName(Cases):
    STATE = "gate"

    def test_edit_tools_at_a_gate(self):
        for name, inp in (("Write", {"file_path": "app.py", "content": ""}),
                          ("Edit", {"file_path": "app.py", "old_string": "a", "new_string": "b"}),
                          ("NotebookEdit", {"notebook_path": "n", "new_source": ""})):
            with self.subTest(name=name):
                self.assertIsNotNone(self.tool(name, inp))


class Minor(Cases):
    def test_reset_message(self):
        self.assertDenied("git reset app.py", "git restore --staged")

    def test_cache_cleanup_allowed(self):
        self.allowed("find . -name '*.pyc' -delete", "find . -type f -name '*.pyc' -delete",
                     "find . -name '*.pyc' -not -path './.git/*' -delete",
                     "find . -type d -name __pycache__ -exec rm -rf {} +")

    def test_other_find_deletes_denied(self):
        self.denied("find . -delete", "find . -name x -delete", "find . -delete -name '*.pyc'",
                    "find . -not -name '*.pyc' -delete", "find . ! -name '*.pyc' -delete",
                    "find . -name '*.pyc' -o -name x -delete", "find .git -name '*.pyc' -delete",
                    "find . -name '*.pyc' -delete , -delete",
                    "find . -name __pycache__ -exec rm -rf {} .git +",
                    "find . -name __pycache__ -exec mv {} x +")

    def test_bundled_short_options_are_all_judged(self):
        self.denied("git grep -nO'sh -c x' a", "git clean -nx", "git grep -lO a")
        self.allowed("git grep -nw a", "git log -M90% -5", "git diff -U5 -C2", "git log -n5")

    def test_inline_spawn(self):
        self.denied("python3 -c \"import subprocess; subprocess.run(['ls'])\"",
                    "node -e \"require('child_process').execSync('ls')\"", word="starts a process")

    def test_total_read_budget(self):
        for i in range(6):
            self.write(f"s{i}.sh", "# pad\n" * 150000)
        self.denied("; ".join(f"bash s{i}.sh" for i in range(6)), word="too large")

    def test_stop_hook_active_must_be_true(self):
        r = stop_status.judge({"last_assistant_message": "no report", "stop_hook_active": "false"})
        self.assertEqual(r.get("decision"), "block")


class NormalWork(Cases):
    def test_everyday_shell_forms(self):
        self.mkdir("src")
        self.mkdir("out")
        self.allowed(
            'if [[ -n "$X" && $Y == *foo* ]]; then echo hi; fi',
            "for i in {1..5}; do echo $i; done", 'while read -r l; do echo "$l"; done < app.py',
            'A=1 B="$HOME" python3 -m unittest', "awk '{print $1, $2}' app.py",
            "git log --format='%h {a,b}' | head", "./gradlew test --tests '*Foo*'",
            "! grep -q foo app.py", "(cd src && ls) && git status",
            'cd "$(git rev-parse --show-toplevel)" && git status', "cp -r src/. out/",
            "cp *.py src/", "cp -R src ../backup", "tar czf - src | tar xzf - -C out",
            "install -m 755 app.py src/app", "git stash show -p",
            "sed -n '1,20p' app.py", "grep -E '(a|b)' app.py | sort | uniq -c",
            '[ "$a" = "$b" ] || exit 1', "git diff -- '*.py'",
            'for f in src/*; do case "$f" in *.py) echo "$f";; esac; done',
            "pytest 'tests/test_x.py::test_y[a-b]'", "echo ${x:-$((1+2))}",
            "tar -xf x.tar --directory vendor", "git -C src apply x.patch",
            "cat > src/x.sh <<EOF\n#!/bin/sh\necho $HOME $((1+2))\nEOF",
            "python3 - <<'EOF'\nd = {'a': [1, 2]}\nprint(d['a'])\nEOF")

    def test_the_reviewers_normal_work_list(self):
        subprocess.run([sys.executable, "-m", "venv", "--without-pip",
                        os.path.join(self.root, ".venv")], check=True, timeout=60,
                       capture_output=True)
        with open(os.path.join(FIXTURES, "normal-work.txt")) as f:
            self.allowed(*[c for c in f.read().strip("\n").split("\n=====\n")
                           if c != "git reset app.py"])


if __name__ == "__main__":
    unittest.main()
