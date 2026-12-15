"""M1F AC2 (decision M1-3, spec §6.5): the project's brief template is pinned with the config
version. Through the CLI, with the real config loader."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import brief, config, ops  # noqa: E402
from m1f_fixture import CliProject  # noqa: E402


def tree(path):
    """Every file under path with its bytes, the records' own git repo included."""
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


class Pinned(CliProject):
    def template(self, first_line):
        path = self.project / brief.OVERRIDE
        path.parent.mkdir(exist_ok=True)
        path.write_text(first_line + "\n" + "".join("${" + f + "}\n" for f in brief.FIELDS),
                        encoding="utf-8")

    def start(self, task="T1", *flags):
        code, out, err = self.cli("stage", "start", task, *flags)
        self.assertEqual(code, 0, err)
        return out

    def test_edit_does_not_change_the_brief_of_a_running_task(self):
        self.template("OLD BRIEF")
        self.new_task()
        self.assertIn("OLD BRIEF\n", self.start())
        before = self.start("T1", "--again")
        self.template("NEW BRIEF")
        self.assertEqual(self.start("T1", "--again"), before)

    def test_adding_or_removing_the_template_does_not_change_it_either(self):
        self.new_task()
        self.start()
        before = self.start("T1", "--again")
        self.template("NEW BRIEF")
        self.assertEqual(self.start("T1", "--again"), before)
        self.new_task("T2")
        self.assertIn("NEW BRIEF\n", self.start("T2"))
        (self.project / brief.OVERRIDE).unlink()
        self.assertIn("NEW BRIEF\n", self.start("T2", "--again"))

    def test_new_and_migrated_tasks_get_the_new_template(self):
        self.template("OLD BRIEF")
        self.new_task("T1")
        self.template("NEW BRIEF")
        self.new_task("T2")
        self.assertIn("NEW BRIEF\n", self.start("T2"))
        code, out, err = self.cli("stage", "start", "T1")      # §8.2: refused until migrated
        self.assertEqual(code, 2, out)
        self.assertIn("a human must migrate it", err)
        self.assertIn("the brief template changed", err)
        self.migrate("T1")
        out = self.start("T1")
        self.assertIn("NEW BRIEF\n", out)
        self.assertNotIn("OLD BRIEF", out)

    def test_no_template_leaves_the_config_version_alone(self):
        cfg = config.load_config(self.project)
        self.assertNotIn("brief_template", cfg)

    def test_the_key_cannot_be_set_in_the_config_file(self):
        path = self.fb / "config.toml"
        path.write_text('brief_template = "x"\n' + path.read_text(encoding="utf-8"),
                        encoding="utf-8")
        _, problems = config.validate_project(self.project)
        self.assertIn("schema.unknown_key", self.codes(problems, "error"))

    def test_broken_template_is_a_config_error(self):
        self.new_task()
        path = self.project / brief.OVERRIDE
        path.parent.mkdir()
        path.write_text("${task}\n")
        before = tree(self.records)
        code, out, _ = self.cli("check")
        self.assertEqual(code, 1)
        self.assertIn("ERROR brief.template_broken", out)
        code, out, err = self.cli("stage", "start", "T1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("flowbook: error: brief.template_broken", err)
        self.assertEqual(tree(self.records), before)
        path.unlink()
        self.assertEqual(ops.load(self.context(), "T1")["state"], "ready")

    def test_stage_done_names_the_template(self):
        self.new_task()
        self.start()
        h.write_stage_files(str(self.project), config.load_config(self.project), "T1", "context", 1)
        self.template("NEW BRIEF")
        code, _, err = self.cli("stage", "done", "T1")
        self.assertEqual(code, 2)
        self.assertIn("the brief template changed", err)

    def test_other_config_edits_do_not_name_the_template(self):
        self.template("OUR BRIEF")
        self.new_task()
        self.edit("config.toml", "max_live_workers = 3", "max_live_workers = 4")
        code, _, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 2)
        self.assertIn("a human must migrate it", err)
        self.assertNotIn("template", err)

    def test_dropped_levels_and_a_new_template_are_both_named(self):
        self.new_task()
        self.drop_levels()
        self.template("NEW BRIEF")
        code, _, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 2)
        self.assertIn("keeps level L2", err)
        self.assertIn("the brief template changed", err)


class MigratePreview(hh.Base):
    """Review N1: the human sees that the template changed before confirming, on both channels."""
    NOTIFY = True
    EFFECT = "effect: changes the brief template"

    def test_tty(self):
        self.cfg["brief_template"] = "NEW"
        code, _, err = self.human("migrate", "T1", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertIn(self.EFFECT, self.term.text())

    def test_code_message(self):
        self.cfg["brief_template"] = "NEW"
        code, _, err = self.request("migrate", "T1", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertIn(self.EFFECT, self.notified()[-1])

    def test_not_shown_when_the_template_is_the_same(self):
        self.cfg["session"] = "fresh"
        code, _, err = self.human("migrate", "T1", "--reason", "r")
        self.assertEqual(code, 0, err)
        self.assertNotIn("template", self.term.text())


if __name__ == "__main__":
    unittest.main()
