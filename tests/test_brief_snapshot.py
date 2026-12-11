"""T11 AC1, AC3: snapshot test. The same events and config snapshot give the same bytes.

Set FLOWBOOK_UPDATE_SNAPSHOT=1 to write the snapshot again after a deliberate change.
"""

import copy
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import brief_fixture as fx  # noqa: E402
from flowbook import brief  # noqa: E402

SNAPSHOT = os.path.join(os.path.dirname(__file__), "fixtures", "brief", "snapshot.md")


class Snapshot(unittest.TestCase):
    def setUp(self):
        st, cfg = fx.state()
        self.text = brief.render(st, cfg)

    def test_matches_snapshot(self):
        if os.environ.get("FLOWBOOK_UPDATE_SNAPSHOT") == "1":
            os.makedirs(os.path.dirname(SNAPSHOT), exist_ok=True)
            with open(SNAPSHOT, "w", encoding="utf-8", newline="\n") as f:
                f.write(self.text)
        with open(SNAPSHOT, encoding="utf-8", newline="") as f:
            self.assertEqual(self.text, f.read())

    def test_same_inputs_same_bytes(self):
        st, cfg = fx.state()
        st2, cfg2 = fx.state(copy.deepcopy(fx.CONFIG))
        self.assertEqual(brief.render(st, cfg).encode(), brief.render(st2, cfg2).encode())

    def test_no_clock_time_hash_or_random_value(self):
        self.assertNotRegex(self.text, r"\d{4}-\d\d-\d\dT\d\d:\d\d")          # event ts
        self.assertNotRegex(self.text, r"\b[0-9a-f]{12,}\b")                  # hashes, stamps
        self.assertNotIn(fx.events()[-1]["hash"][:12], self.text)

    def test_absolute_paths_only_where_the_spec_puts_them(self):
        """Repos (worktree) and the staging folder hold absolute paths (§2.2, §4.4)."""
        for line in self.text.splitlines():
            if re.search(r"(^|[\s(])/", line):
                self.assertTrue(line.startswith("- home (home repo):")
                                or line == "/work/home/.flowbook/staging/T7/plan-2/", line)

    def test_ends_with_one_newline(self):
        self.assertTrue(self.text.endswith("\n") and not self.text.endswith("\n\n"))


if __name__ == "__main__":
    unittest.main()
