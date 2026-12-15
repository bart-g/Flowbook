"""M1F AC3: `flowbook check` runs the evidence check (spec §10 C6)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from m1f_fixture import CliProject  # noqa: E402


class EvidenceInCheck(CliProject):
    def setUp(self):
        super().setUp()
        self.new_task()
        w = self.context(h.WORKER)
        h.run_stage(str(self.project), w.config, "T1", w, {"context.md": "what I read\n"})
        self.file = self.records / "tasks" / "T1" / "evidence" / "context-1" / "context.md"

    def test_clean_evidence_passes_and_nothing_is_skipped(self):
        code, out, err = self.cli("check")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("C6", out)
        self.assertNotIn("SKIP", out)

    def test_changed_evidence_fails_check(self):
        self.file.write_text("changed by hand\n")
        code, out, _ = self.cli("check")
        self.assertEqual(code, 1, out)
        self.assertIn("ERROR C6.mismatch T1:evidence/context-1/context.md", out)

    def test_missing_evidence_fails_check(self):
        self.file.unlink()
        code, out, _ = self.cli("check")
        self.assertEqual(code, 1, out)
        self.assertIn("ERROR C6.missing T1:evidence/context-1/context.md", out)


if __name__ == "__main__":
    unittest.main()
