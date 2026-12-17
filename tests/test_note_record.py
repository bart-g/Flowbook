"""T17 AC5 (decision M2-3): `flowbook record note` writes `note.added` (spec §3.4): `kind`
(`decision` or `note`) and `text`. Any agent may write it; closed tasks accept it (§8.2)."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402

W = "worker:fb-w1"
M = "manager:mgr"


class RecordNote(hh.Base):
    def note(self, *argv, actor=W):
        return self.cli(["record", "note", "T1", *argv], actor=actor)

    def test_note_is_the_default_kind(self):
        code, out, err = self.note("Used the stdlib csv module.")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual((ev["type"], ev["actor"], ev["channel"]),
                         ("note.added", h.WORKER, "agent"))
        self.assertEqual(ev["data"], {"kind": "note", "text": "Used the stdlib csv module."})
        self.assertIn("note recorded", out)

    def test_decision(self):
        code, _, err = self.note("Keep the old order (Bart, Q1).", "--kind", "decision",
                                 actor=M)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["data"],
                         {"kind": "decision", "text": "Keep the old order (Bart, Q1)."})

    def test_shown_in_task_show(self):
        self.note("first")
        self.note("second", "--kind", "decision")
        _, shown, _ = self.cli(["task", "show", "T1"], actor=W)
        self.assertIn("## Notes and decisions\n\n- note: first\n- decision: second\n", shown)

    def test_text_kept_as_given(self):
        text = "  two  spaces\nand a second line  "
        code, _, err = self.note(text)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["data"]["text"], text)

    def test_allowed_on_a_closed_task(self):
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "not needed"})
        code, _, err = self.note("why it was cancelled", actor=M)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["type"], "note.added")

    def test_any_agent_kind_on_its_task(self):
        code, _, err = self.note("from a subagent", actor="subagent:s1")
        self.assertEqual(code, 0, err)

    def refused(self, *argv, actor=W, says=""):
        before = self.raw_records()
        code, out, err = self.note(*argv, actor=actor)
        self.assertEqual(code, 2, (out, err))
        self.assertIn(says, err)
        self.assertEqual(self.raw_records(), before)

    def test_empty_text_refused(self):
        self.refused("   ", says="empty")

    def test_worker_of_another_task_refused(self):
        self.refused("x", actor="worker:someone-else", says="not assigned")

    def test_unknown_kind_refused_by_the_parser(self):
        with self.assertRaises(SystemExit):
            self.note("x", "--kind", "lesson")

    def test_data_rules_apply(self):
        self.refused("password=" + "a" * 24, says="data rule")

    def test_length_limit(self):
        from flowbook.record_kinds import note
        self.assertEqual(note.TEXT_MAX, 4000)
        self.refused("n" * 4001, says="the note is 4001 characters; the limit is 4000")
        code, _, err = self.note("n" * 4000)
        self.assertEqual(code, 0, err)
