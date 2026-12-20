"""T16 H4: a turn may end only with a `STATUS:` line in the last assistant message."""

import json
import os
import tempfile
import unittest

from flowbook.hooks import stop_status


def stop_event(transcript=None, last=None, active=False):
    ev = {"session_id": "s", "transcript_path": transcript or "/nonexistent",
          "cwd": "/tmp", "permission_mode": "default", "hook_event_name": "Stop",
          "stop_hook_active": active}
    if last is not None:
        ev["last_assistant_message"] = last
    return ev


def transcript(*texts):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}) + "\n")
        for t in texts:
            content = [{"type": "tool_use", "name": "Bash", "input": {}}] if t is None else \
                [{"type": "text", "text": t}]
            f.write(json.dumps({"type": "assistant",
                                "message": {"role": "assistant", "content": content}}) + "\n")
    return path


class Status(unittest.TestCase):
    def test_missing_status_blocks(self):
        out = stop_status.judge(stop_event(last="All done."))
        self.assertEqual(out["decision"], "block")
        self.assertIn("STATUS:", out["reason"])

    def test_status_line_allows(self):
        for text in ("STATUS: Done\nDONE: x\nNEXT: y", "Summary.\n\nSTATUS: Working",
                     "  STATUS: Blocked", "**STATUS:** Waiting", "`STATUS: Done`",
                     "> STATUS: Done"):
            with self.subTest(text=text):
                self.assertIsNone(stop_status.judge(stop_event(last=text)))

    def test_status_must_start_a_line_and_have_a_value(self):
        for text in ("I will write STATUS: later", "STATUS:", "status: done", "STATUS:   \n"):
            with self.subTest(text=text):
                self.assertIsNotNone(stop_status.judge(stop_event(last=text)))

    def test_reads_transcript_when_no_last_message(self):
        p = transcript("STATUS: Done")
        self.addCleanup(os.remove, p)
        self.assertIsNone(stop_status.judge(stop_event(transcript=p)))
        q = transcript("STATUS: Done", None, "Ended without it.")
        self.addCleanup(os.remove, q)
        self.assertIsNotNone(stop_status.judge(stop_event(transcript=q)))

    def test_last_text_after_tool_use_counts(self):
        p = transcript("Working on it.", None, "Finished.\nSTATUS: Done")
        self.addCleanup(os.remove, p)
        self.assertIsNone(stop_status.judge(stop_event(transcript=p)))

    def test_second_stop_lets_the_turn_end_with_a_message(self):
        out = stop_status.judge(stop_event(last="no status", active=True))
        self.assertNotIn("decision", out)
        self.assertIn("STATUS:", out["systemMessage"])

    def test_unreadable_transcript_blocks(self):
        out = stop_status.judge(stop_event(transcript="/nonexistent/x.jsonl"))
        self.assertEqual(out["decision"], "block")


if __name__ == "__main__":
    unittest.main()
