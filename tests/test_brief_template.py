"""T11 AC2, AC4: the brief comes from a template; a project file wins; a bad one is a named error."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import brief_fixture as fx  # noqa: E402
from flowbook import brief, project  # noqa: E402


def full_template(extra=""):
    return extra + "".join("${" + f + "}\n" for f in brief.FIELDS)


class Template(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.path = os.path.join(self.root, brief.OVERRIDE)
        self.st, self.cfg = fx.state()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, data, mode="w"):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, mode) as f:
            f.write(data)

    def error(self, code):
        with self.assertRaises(brief.BriefError) as cm:
            brief.load_template(self.root)
        self.assertEqual(cm.exception.code, code)
        self.assertIn(brief.OVERRIDE, str(cm.exception))
        return cm.exception

    def test_override_path(self):
        self.assertEqual(brief.OVERRIDE, os.path.join(".flowbook", "templates", "brief.md"))

    def test_default_template_is_a_package_file(self):
        p = os.path.join(os.path.dirname(brief.__file__), "templates", "brief.md")
        with open(p, encoding="utf-8") as f:
            self.assertEqual(brief.default_template(), f.read())
        brief.check_template(brief.default_template(), "default")

    def test_no_override_uses_default(self):
        self.assertIsNone(brief.load_template(self.root))
        self.assertEqual(brief.render(self.st, self.cfg, None),
                         brief.render(self.st, self.cfg, brief.default_template()))

    def test_project_file_wins(self):
        self.write(full_template("PROJECT BRIEF\n"))
        tpl = brief.load_template(self.root)
        text = brief.render(self.st, self.cfg, tpl)
        self.assertTrue(text.startswith("PROJECT BRIEF\n"))
        self.assertIn("/work/home/.flowbook/staging/T7/plan-2/", text)

    def test_dollar_escape_is_allowed(self):
        self.write(full_template("Costs are in $$.\n"))
        self.assertIn("Costs are in $.", brief.render(self.st, self.cfg,
                                                      brief.load_template(self.root)))

    def test_dangling_link_is_missing(self):
        os.makedirs(os.path.dirname(self.path))
        os.symlink(os.path.join(self.root, "nowhere.md"), self.path)
        self.error("brief.template_missing")

    def test_folder_is_missing(self):
        os.makedirs(self.path)
        self.error("brief.template_missing")

    def test_field_left_out_is_broken(self):
        self.write(full_template().replace("${report}\n", ""))
        e = self.error("brief.template_broken")
        self.assertIn("report", str(e))

    def test_unknown_field_is_broken(self):
        self.write(full_template("${tracker_url}\n"))
        e = self.error("brief.template_broken")
        self.assertIn("tracker_url", str(e))

    def test_bad_dollar_syntax_is_broken(self):
        self.write(full_template("Pay $5 now.\n"))
        self.error("brief.template_broken")

    def test_not_utf8_is_broken(self):
        self.write(full_template().encode("utf-8") + b"\xff\xfe", mode="wb")
        self.error("brief.template_broken")

    def test_empty_file_is_broken(self):
        self.write("")
        self.error("brief.template_broken")

    def test_error_is_a_project_error(self):
        """So `flowbook stage start` reports it as `flowbook: error: ...` and exits 1."""
        self.assertTrue(issubclass(brief.BriefError, project.ProjectError))


if __name__ == "__main__":
    unittest.main()
