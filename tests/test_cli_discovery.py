"""AC5 and AC7: verb discovery, --help, standard library only, no tool names in the core."""

import ast
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from flowbook import cli

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "flowbook"

# Names of real trackers, code hosts, build tools and report styles. The core must not name them.
TOOL_NAMES = ["github", "gitlab", "bitbucket", "gerrit", "jira", "linear", "youtrack", "trello",
              "asana", "npm", "yarn", "maven", "gradle", "bazel", "jenkins", "circleci",
              "slack", "teams", "confluence", "notion", "html report", "pdf"]


class Discovery(unittest.TestCase):
    def test_discovers_init_and_check(self):
        names = cli.discover_verbs()
        self.assertIn("init", names)
        self.assertIn("check", names)

    def test_help_lists_verbs(self):
        out = subprocess.run([sys.executable, "-m", "flowbook", "--help"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        for verb in cli.discover_verbs():
            self.assertIn(verb, out)


class Hygiene(unittest.TestCase):
    def py_files(self):
        return sorted(PACKAGE.rglob("*.py"))

    def test_standard_library_only(self):
        for path in self.py_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    mods = [node.module]
                else:
                    continue
                for mod in mods:
                    top = mod.split(".")[0]
                    self.assertTrue(top == "flowbook" or top in sys.stdlib_module_names,
                                    f"{path.name}: {mod}")

    def test_core_names_no_tools(self):
        for path in sorted(PACKAGE.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".toml", ".md"}:
                continue
            text = path.read_text(encoding="utf-8").lower()
            for name in TOOL_NAMES:
                self.assertIsNone(re.search(r"\b" + re.escape(name) + r"\b", text),
                                  f"{path.relative_to(ROOT)} names {name}")
