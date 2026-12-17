"""T17 AC1, AC3: the whole path. A worker asks, blocks, the human answers, the worker unblocks;
the answer is in `events.jsonl` with its time, in `task show` and in the next brief."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402

W = "worker:fb-w1"
M = "manager:mgr"
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")


class WholePath(hh.Base):
    def ok(self, result):
        code, out, err = result
        self.assertEqual(code, 0, err)
        return out

    def ask_and_block(self):
        self.ok(self.cli(["stage", "start", "T1"], actor=W))
        out = self.ok(self.cli(["record", "question", "T1", "Keep the old column order?",
                                "--option", "yes, keep it", "--option", "no, sort by name",
                                "--recommend", "1"], actor=W))
        self.assertIn("question 1", out)
        self.ok(self.cli(["stage", "block", "T1", "--reason", "need an answer",
                          "--question", "1"], actor=W))
        self.assertEqual(self.state()["state"], "blocked")

    def answered_line(self):
        with open(os.path.join(self.root, ".flowbook/records/tasks/T1/events.jsonl"),
                  encoding="utf-8") as f:
            lines = [json.loads(x) for x in f.read().splitlines()]
        (ev,) = [e for e in lines if e["type"] == "question.answered"]
        return ev

    def test_question_answer_show_and_brief(self):
        self.ask_and_block()
        # open: task show lists the options, the recommended one and "open"
        shown = self.ok(self.cli(["task", "show", "T1"], actor=W))
        self.assertIn("- Q1: Keep the old column order? — options: 1. yes, keep it "
                      "(recommended); 2. no, sort by name — open", shown)
        self.assertIn("Waiting on an answer to an open question.", shown)

        self.ok(self.human("answer", "T1", "1", "no,", "sort", "by", "name"))

        # AC1: the answer is a line in events.jsonl, with its time
        ev = self.answered_line()
        self.assertRegex(ev["ts"], TS)
        self.assertEqual(ev["data"], {"n": 1, "answer": "no, sort by name", "relayed": False})

        self.ok(self.cli(["stage", "unblock", "T1", "--answer-ref", "1"], actor=W))
        self.assertEqual(self.state()["state"], "running")

        shown = self.ok(self.cli(["task", "show", "T1"], actor=W))
        self.assertIn(f"— answered {ev['ts']}: no, sort by name", shown)
        self.assertNotIn("(relayed)", shown)

        # the brief of the running attempt, printed again
        brief = self.ok(self.cli(["stage", "start", "T1", "--again"], actor=W))
        self.assertIn("- Q1: Keep the old column order? — no, sort by name\n", brief)

        # and the brief of the next stage
        st = self.state()["running"]
        h.write_stage_files(self.root, self.cfg, "T1", st["stage"], st["attempt"])
        self.ok(self.cli(["stage", "done", "T1"], actor=W))
        brief = self.ok(self.cli(["stage", "start", "T1"], actor=W))
        self.assertIn("Stage: task · plan", brief)
        self.assertIn("- Q1: Keep the old column order? — no, sort by name\n", brief)

    def test_relayed_path(self):
        self.ask_and_block()
        self.ok(self.cli(["record", "answer", "T1", "1", "yes, keep it"], actor=M))
        ev = self.answered_line()
        self.assertRegex(ev["ts"], TS)
        self.assertTrue(ev["data"]["relayed"])
        self.ok(self.cli(["stage", "unblock", "T1", "--answer-ref", "1"], actor=W))
        shown = self.ok(self.cli(["task", "show", "T1"], actor=W))
        self.assertIn(f"— answered {ev['ts']}: yes, keep it (relayed)", shown)

    def test_unblock_refused_before_the_answer(self):
        self.ask_and_block()
        code, _, err = self.cli(["stage", "unblock", "T1", "--answer-ref", "1"], actor=W)
        self.assertEqual(code, 2, err)
        self.assertIn("not answered", err)

    def test_open_question_waits_on_the_human_on_the_board(self):
        self.ok(self.cli(["record", "question", "T1", "q", "--option", "a", "--option", "b",
                          "--recommend", "1"], actor=M))
        with open(os.path.join(self.root, ".flowbook/records/board.md"), encoding="utf-8") as f:
            waiting = f.read().split("\n## ")[1]
        self.assertTrue(waiting.startswith("Waiting on you"), waiting)
        self.assertIn("| T1 |", waiting)

    def test_old_question_lines_render_as_before(self):
        """A question recorded without options (older records) keeps the old task.md line."""
        ops.append(self.w, "T1", "question.asked", {"n": 1, "text": "old", "options": [],
                                                    "recommendation": ""})
        ops.append(self.m, "T1", "question.answered", {"n": 1, "answer": "a", "relayed": True})
        shown = self.ok(self.cli(["task", "show", "T1"], actor=W))
        self.assertIn("- Q1: old — answered: a (relayed)\n", shown)


class MultiLine(hh.Base):
    def test_new_lines_do_not_break_the_list(self):
        code, _, err = self.cli(["record", "question", "T1", "Line one\n## Not a heading",
                                 "--option", "a\nb", "--option", "c", "--recommend", "1"],
                                actor=W)
        self.assertEqual(code, 0, err)
        _, shown, _ = self.cli(["task", "show", "T1"], actor=W)
        self.assertIn("- Q1: Line one ## Not a heading — options: 1. a b (recommended); 2. c "
                      "— open\n", shown)
        self.assertNotIn("\n## Not a heading", shown)
