"""M1F AC5: a broken or missing config gives one `flowbook: ...` line and a non-zero exit."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from flowbook import config  # noqa: E402
from m1f_fixture import CliProject  # noqa: E402

COMMANDS = (("task", "status", "T1"), ("stage", "start", "T1"), ("render", "board"),
            ("record", "draft", "T1", "d.md", "--target", "t"), ("human", "cancel", "T1", "--reason", "r"))


class OneLine(CliProject):
    def setUp(self):
        super().setUp()
        self.new_task()

    def assert_one_line(self, *words):
        for argv in COMMANDS:
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv)
                self.assertEqual(code, 1, err)
                self.assertEqual(out, "")
                self.assertEqual(len(err.splitlines()), 1, err)
                self.assertTrue(err.startswith("flowbook: error: "), err)
                for word in words:
                    self.assertIn(word, err)

    def test_missing_config(self):
        (self.fb / "config.toml").unlink()
        self.assert_one_line("config.missing", "flowbook init")

    def test_not_toml(self):
        (self.fb / "config.toml").write_text("version = = 1\n")
        self.assert_one_line("config.parse")

    def test_not_utf8(self):
        (self.fb / "config.toml").write_bytes(b"version = 1 # \xff\xfe\n")
        self.assert_one_line("config.parse")

    def test_several_problems_are_still_one_line(self):
        path = self.fb / "config.toml"
        path.write_text("aa = 1\nbb = 2\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.assert_one_line("schema.unknown_key aa", "1 more", "flowbook check")

    def test_wrong_types(self):
        path = self.fb / "config.toml"
        good = path.read_text(encoding="utf-8")
        path.write_text(good.replace('[pack]\nskills_required = ["stage_skills/plan.md"]', "")
                        .replace("version = 1", "version = 1\npack = 5"), encoding="utf-8")
        self.assert_one_line("schema.type", "pack: must be a table")
        code, out, _ = self.cli("check")
        self.assertEqual(code, 1)
        self.assertIn("ERROR schema.type", out)


class WrongTypesNeverCrash(CliProject):
    def test_flow_tables(self):
        raw, _ = config.read_raw(self.project)
        for key, value in (("close", "tests"), ("close", {"requires": 5}), ("rounds", "execute"),
                           ("gates", 5), ("stages", 5), ("stages", [5])):
            with self.subTest(key=key, value=value):
                flow = dict(raw["flows"]["feature"], **{key: value})
                _, problems = config.validate(dict(raw, flows={"feature": flow}))
                self.assertIn("schema.type", self.codes(problems, "error"))

    def test_stage_checks_and_level_gates(self):
        raw, _ = config.read_raw(self.project)
        stages = [dict(raw["flows"]["feature"]["stages"][0], checks=[["tests"]])]
        flow = dict(raw["flows"]["feature"], stages=stages)
        _, problems = config.validate(dict(raw, flows={"feature": flow}))
        self.assertIn("schema.type", self.codes(problems, "error"))
        levels = dict(raw["levels"], L1={"gates": [["ship"]]})
        _, problems = config.validate(dict(raw, levels=levels))
        self.assertIn("schema.type", self.codes(problems, "error"))


if __name__ == "__main__":
    unittest.main()
