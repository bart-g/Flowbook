"""T30: samples/make-repo.sh makes one sample into its own git repo, without the answer keys."""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SAMPLES_DIR = REPO / "samples"
SCRIPT = SAMPLES_DIR / "make-repo.sh"
TIMEOUT = 60


def load_check():
    spec = importlib.util.spec_from_file_location("samples_check", SAMPLES_DIR / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECK = load_check()
NAMES = [sample["name"] for sample in CHECK.SAMPLES]


def files_under(root):
    """Every file and symlink under root, except those in the top .git, as relative paths."""
    return sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*")
        if (path.is_symlink() or not path.is_dir()) and path.relative_to(root).parts[0] != ".git"
    )


def copy_samples(checkout):
    """Copy samples/ to a scratch checkout, so a test can change it."""
    shutil.copytree(SAMPLES_DIR, checkout / "samples")
    return checkout / "samples" / "make-repo.sh"


class MakeRepoCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="t30-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.systmp = self.tmp / "systmp"
        self.home = self.tmp / "home"
        self.systmp.mkdir()
        self.home.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "HERDR_", "FLOWBOOK_"))}
        self.env.update(TMPDIR=str(self.systmp), HOME=str(self.home))
        self.env.pop("XDG_CONFIG_HOME", None)

    def make(self, *args, script=SCRIPT, cwd=None, **env):
        return subprocess.run(
            ["/bin/bash", str(script), *map(str, args)], cwd=cwd or self.tmp,
            env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=TIMEOUT,
        )

    def made(self, *args, **kwargs):
        result = self.make(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1, result.stdout)
        return Path(lines[0])

    def refused(self, *args, says, **kwargs):
        result = self.make(*args, **kwargs)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertIn(says, result.stderr)

    def git(self, repo, *args):
        return subprocess.run(
            ["git", "-C", str(repo), *args], env=self.env, check=True, capture_output=True,
            text=True, timeout=TIMEOUT,
        ).stdout


class EachSample(MakeRepoCase):
    def test_every_sample_folder_is_covered(self):
        folders = [p.name for p in SAMPLES_DIR.iterdir() if p.is_dir() and p.name != "__pycache__"]
        self.assertEqual(sorted(folders), sorted([*NAMES, "keys"]))

    def test_one_commit_clean_tree_local_identity(self):
        for name in NAMES:
            with self.subTest(name):
                repo = self.made(name)
                self.assertEqual(self.git(repo, "rev-list", "--all", "--count").strip(), "1")
                self.assertEqual(self.git(repo, "status", "--porcelain", "--ignored"), "")
                self.assertEqual(self.git(repo, "remote"), "")
                self.assertTrue(self.git(repo, "config", "--local", "user.name").strip())
                self.assertTrue(self.git(repo, "config", "--local", "user.email").strip())

    def test_same_files_as_the_sample_and_no_answer_key(self):
        keys = {p.read_bytes(): p.name for p in (SAMPLES_DIR / "keys").rglob("*") if p.is_file()}
        self.assertTrue(keys)
        for name in NAMES:
            with self.subTest(name):
                repo = self.made(name)
                tracked = self.git(repo, "ls-files").splitlines()
                source = subprocess.run(
                    ["git", "ls-files"], cwd=SAMPLES_DIR / name, env=self.env, check=True,
                    capture_output=True, text=True, timeout=TIMEOUT).stdout.splitlines()
                self.assertEqual(sorted(tracked), sorted(source))
                self.assertEqual(files_under(repo), sorted(tracked))
                for file in tracked:
                    content = (repo / file).read_bytes()
                    self.assertEqual(content, (SAMPLES_DIR / name / file).read_bytes(), file)
                    self.assertNotIn(content, keys, file)
                    self.assertNotIn(b"answer key", content.lower(), file)
                    self.assertNotIn("keys", Path(file).parts)

    def test_no_path_back_into_flowbook(self):
        for name in NAMES:
            with self.subTest(name):
                repo = self.made(name)
                history = self.git(repo, "log", "-p", "--all", "--format=fuller")
                self.assertNotIn(str(REPO), history)
                self.assertNotIn("samples/", history)
                for path in repo.rglob("*"):  # .git included
                    self.assertFalse(path.is_symlink(), path)
                    if path.is_file():
                        self.assertNotIn(os.fsencode(REPO), path.read_bytes(), path)
                self.assertFalse((repo / ".git/objects/info/alternates").exists())

    def test_builds_and_tests_in_time_and_stays_clean(self):
        for sample in CHECK.SAMPLES:
            with self.subTest(sample["name"]):
                if shutil.which(sample["tool"]) is None:
                    self.skipTest(f"{sample['tool']} is not installed")
                repo = self.made(sample["name"])
                start = time.monotonic()
                for step in ("build", "test"):
                    done = subprocess.run(sample[step], cwd=repo, env=self.env, timeout=TIMEOUT,
                                          capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertLess(time.monotonic() - start, 60)
                self.assertEqual(self.git(repo, "status", "--porcelain"), "")


class Destination(MakeRepoCase):
    def test_default_is_a_new_folder_under_the_system_temp_folder(self):
        first, second = self.made(NAMES[0]), self.made(NAMES[0])
        self.assertNotEqual(first, second)
        for repo in (first, second):
            self.assertEqual(repo.parent, self.systmp)

    def test_new_relative_and_empty_destinations(self):
        (self.tmp / "empty").mkdir()
        for dest in ("new", "with space", "-dash", "empty", self.tmp / "absolute"):
            with self.subTest(dest=dest):
                repo = self.made(NAMES[0], dest)
                self.assertEqual(repo, self.tmp / dest)
                self.assertTrue((repo / ".git").is_dir())

    def test_refuses_a_destination_that_is_in_use(self):
        full = self.tmp / "full"
        full.mkdir()
        (full / ".hidden").write_text("mine")
        (self.tmp / "file").write_text("mine")
        self.refused(NAMES[0], full, says="not empty")
        self.refused(NAMES[0], self.tmp / "file", says="not a folder")
        self.refused(NAMES[0], self.tmp / "no" / "parent", says="does not exist")
        self.refused(NAMES[0], "", says="empty")
        self.assertEqual(files_under(full), [".hidden"])
        self.assertEqual((self.tmp / "file").read_text(), "mine")
        self.assertFalse((self.tmp / "no").exists())

    def test_refuses_a_destination_inside_flowbook_or_another_repo(self):
        checkout = self.tmp / "flowbook"  # not a git repo, as after a download
        script = copy_samples(checkout)
        inside = checkout / "scratch"
        self.refused(NAMES[0], inside, script=script, says="inside")
        (self.tmp / "link").symlink_to(checkout)
        self.refused(NAMES[0], self.tmp / "link" / "scratch", script=script, says="inside")
        self.refused(NAMES[0], script=script, says="inside", TMPDIR=str(checkout))
        self.assertEqual([p.name for p in checkout.iterdir()], ["samples"])

        other = self.tmp / "other"
        (other / ".git").mkdir(parents=True)
        self.refused(NAMES[0], other / "scratch", says="inside")
        self.assertFalse((other / "scratch").exists())


class Names(MakeRepoCase):
    def test_refuses_an_unknown_name(self):
        for name in ("nope", "keys", "keys/inventory-py", ".", "..", "", "inventory-py/",
                     "*", "README.md", "../samples/inventory-py"):
            with self.subTest(name):
                self.refused(name, says="unknown sample")
        self.assertEqual(list(self.systmp.iterdir()), [])

    def test_usage(self):
        self.refused(says="usage")
        self.refused(NAMES[0], "a", "b", says="usage")


class Isolation(MakeRepoCase):
    def test_the_callers_git_settings_are_neither_used_nor_changed(self):
        hooks = self.tmp / "hooks"
        hooks.mkdir()
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
        (hooks / "pre-commit").chmod(0o755)
        (self.tmp / "ignore").write_text("*.md\n")
        config = self.home / ".gitconfig"
        config.write_text(
            f"[core]\n\thooksPath = {hooks}\n\texcludesFile = {self.tmp}/ignore\n"
            "[commit]\n\tgpgSign = true\n[user]\n\tname = Real Person\n\temail = real@example.invalid\n")
        before = config.read_bytes()
        victim = self.tmp / "victim"
        subprocess.run(["git", "init", "-q", str(victim)], env=self.env, check=True, timeout=TIMEOUT)
        victim_files = {p: p.read_bytes() for p in victim.rglob("*") if p.is_file()}

        repo = self.made(NAMES[0], GIT_DIR=str(victim / ".git"), GIT_WORK_TREE=str(victim),
                         GIT_INDEX_FILE=str(victim / "index"), GIT_AUTHOR_NAME="Real Person")

        self.assertEqual(config.read_bytes(), before)
        self.assertEqual({p: p.read_bytes() for p in victim.rglob("*") if p.is_file()}, victim_files)
        self.assertNotIn("Real Person", self.git(repo, "log", "--format=%an %cn"))
        self.assertIn("README.md", self.git(repo, "ls-files"))

    def test_build_leftovers_in_the_sample_are_not_copied(self):
        script = copy_samples(self.tmp / "flowbook")
        sample = script.parent / "inventory-py"
        (sample / "inventory" / "__pycache__").mkdir(exist_ok=True)
        (sample / "inventory" / "__pycache__" / "stock.pyc").write_text(str(sample))
        (sample / ".DS_Store").write_text("x")
        repo = self.made("inventory-py", script=script)
        self.assertEqual([f for f in files_under(repo) if "pycache" in f or "DS_Store" in f], [])

    def test_a_failed_run_leaves_nothing_behind(self):
        fake = self.tmp / "bin"
        fake.mkdir()
        (fake / "git").write_text("#!/bin/sh\necho broken >&2\nexit 1\n")
        (fake / "git").chmod(0o755)
        path = f"{fake}{os.pathsep}{self.env['PATH']}"
        (self.tmp / "empty").mkdir()
        for args in ((), ("new",), ("empty",)):
            with self.subTest(args):
                result = self.make(NAMES[0], *args, PATH=path)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
        self.assertEqual(list(self.systmp.iterdir()), [])
        self.assertFalse((self.tmp / "new").exists())
        self.assertEqual(list((self.tmp / "empty").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
