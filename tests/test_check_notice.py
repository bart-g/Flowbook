"""M1F AC1 (decision M1-15, spec §10 C13): `flowbook check` names each open task that has a level
while the live config has no levels. A notice: not an error, and the exit code stays the same."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402
from m1f_fixture import CliProject  # noqa: E402


class LevelsNotice(CliProject):
    def notices(self, *flags):
        code, out, err = self.cli("check", *flags)
        self.assertEqual(code, 0, out + err)
        return [x for x in out.splitlines() if x.startswith("NOTICE")], out

    def test_names_each_open_task_and_exits_0(self):
        self.new_task("T1")
        self.new_task("T2", level="L1")
        self.drop_levels()
        lines, out = self.notices()
        self.assertEqual(len(lines), 2, out)
        for line, task, level in zip(lines, ("T1", "T2"), ("L2", "L1")):
            self.assertIn("C13.level_without_levels", line)
            self.assertIn(task, line)
            self.assertIn(level, line)
        self.assertIn("0 error(s), 0 warning(s), 2 notice(s)", out)

    def test_quiet_still_prints_the_notice(self):
        self.new_task("T1")
        self.drop_levels()
        self.assertEqual(len(self.notices("--quiet")[0]), 1)

    def test_no_notice_while_the_config_has_levels(self):
        self.new_task("T1")
        lines, out = self.notices()
        self.assertEqual(lines, [])
        self.assertIn("0 error(s), 0 warning(s)\n", out)

    def test_closed_migrated_and_no_level_tasks_are_not_named(self):
        self.new_task("T1")
        self.new_task("T2")
        ops.append(self.context(h.HUMAN, "tty"), "T1", "task.cancelled", {"reason": "r"})
        self.drop_levels()
        self.migrate("T2")
        self.new_task("T3", level=None)
        self.assertEqual(self.notices()[0], [])


if __name__ == "__main__":
    unittest.main()
