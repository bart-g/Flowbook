"""AC3 and AC2 (events.jsonl): canonical form, hash chain, Appendix A, envelope checks."""

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from flowbook import events  # noqa: E402

SPEC = os.path.join(os.path.dirname(__file__), "..", "docs", "spec.md")


def appendix_a_lines():
    with open(SPEC, encoding="utf-8") as f:
        text = f.read()
    part = text.split("## Appendix A", 1)[1]
    block = re.search(r"```text\n(.*?)```", part, re.S).group(1)
    return [line for line in block.splitlines() if line.strip()]


class AppendixA(unittest.TestCase):
    def test_vector_reseals_byte_for_byte(self):
        lines = appendix_a_lines()
        self.assertEqual(len(lines), 3)
        prev = events.ZERO_HASH
        for line in lines:
            ev = json.loads(line)
            body = {k: v for k, v in ev.items() if k not in ("hash", "prev")}
            sealed = events.seal(body, prev)
            self.assertEqual(events.line(sealed), (line + "\n").encode("utf-8"))
            prev = sealed["hash"]

    def test_vector_verifies(self):
        evs = [json.loads(line) for line in appendix_a_lines()]
        self.assertIsNone(events.verify_chain(evs))

    def test_tamper_attempt_fails_at_seq_3(self):
        evs = [json.loads(line) for line in appendix_a_lines()]
        evs[2]["data"]["attempt"] = 2
        self.assertEqual(events.verify_chain(evs), 3)

    def test_reorder_and_delete_detected(self):
        evs = [json.loads(line) for line in appendix_a_lines()]
        self.assertEqual(events.verify_chain([evs[0], evs[2], evs[1]]), 2)
        self.assertEqual(events.verify_chain([evs[0], evs[2]]), 2)
        self.assertEqual(events.verify_chain(evs[1:]), 1)


class Canonical(unittest.TestCase):
    def test_canonical_form(self):
        self.assertEqual(events.canonical({"b": 1, "a": "é"}), '{"a":"é","b":1}'.encode())

    def test_ts_format(self):
        self.assertRegex(events.now_ts(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


class Envelope(unittest.TestCase):
    def good(self):
        return json.loads(appendix_a_lines()[0])

    def test_known_event_passes(self):
        events.check_envelope(self.good())

    def test_unknown_type_is_error(self):
        ev = self.good()
        ev["type"] = "task.teleported"
        with self.assertRaises(events.EnvelopeError):
            events.check_envelope(ev)

    def test_unknown_v_is_error(self):
        ev = self.good()
        ev["v"] = 2
        with self.assertRaises(events.EnvelopeError):
            events.check_envelope(ev)

    def test_missing_key_is_error(self):
        ev = self.good()
        del ev["channel"]
        with self.assertRaises(events.EnvelopeError):
            events.check_envelope(ev)

    def test_catalogue_is_complete(self):
        expected = {
            "task.created", "task.assigned", "task.updated", "task.repos_changed",
            "task.criteria_changed", "task.config_migrated", "stage.started", "attempt.aborted",
            "contract.failed", "stage.done", "stage.blocked", "stage.unblocked", "gate.requested",
            "gate.answered", "gate.withdrawn", "level.raised", "level.lowered", "evidence.added",
            "question.asked", "question.answered", "note.added", "correction.added",
            "lesson.added", "outbox.drafted", "outbox.approved", "outbox.posted",
            "outbox.withdrawn", "task.shipped", "round.started", "cancel.requested",
            "task.cancelled", "task.retyped", "task.closed", "task.reopened",
            "approval.code_issued", "approval.code_used", "score.written", "record.repaired"}
        self.assertEqual(set(events.CATALOGUE), expected)


if __name__ == "__main__":
    unittest.main()
