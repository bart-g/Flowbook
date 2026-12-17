"""T17 AC2, AC3, AC7: `flowbook record question` writes `question.asked` (spec §3.4) with a number
the CLI gives, at least two options and one recommended option."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402

W = "worker:fb-w1"
M = "manager:mgr"


class RecordQuestion(hh.Base):
    def ask(self, *extra, text="Keep the old column order?", actor=W):
        return self.cli(["record", "question", "T1", text, *extra], actor=actor)

    def test_event_has_the_spec_fields(self):
        code, out, err = self.ask("--option", "yes", "--option", "no", "--recommend", "2")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual(ev["type"], "question.asked")
        self.assertEqual(ev["actor"], h.WORKER)
        self.assertEqual(ev["channel"], "agent")
        self.assertEqual(ev["data"], {"n": 1, "text": "Keep the old column order?",
                                      "options": ["yes", "no"], "recommendation": "no"})
        self.assertIn("question 1", out)
        self.assertIn("--question 1", out)   # says how to block on it

    def test_numbers_are_given_by_the_cli_in_order(self):
        for i in range(1, 4):
            code, out, err = self.ask("--option", "a", "--option", "b", "--recommend", "1",
                                      text=f"question {i}")
            self.assertEqual(code, 0, err)
        self.assertEqual([e["data"]["n"] for e in self.events()
                          if e["type"] == "question.asked"], [1, 2, 3])
        self.assertEqual(sorted(self.state()["questions"]), ["1", "2", "3"])

    def test_no_option_for_a_number(self):
        with self.assertRaises(SystemExit):
            self.ask("--option", "a", "--option", "b", "--recommend", "1", "--n", "7")

    def test_manager_may_ask(self):
        code, _, err = self.ask("--option", "a", "--option", "b", "--recommend", "1", actor=M)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["actor"], h.MANAGER)

    def test_text_is_kept_as_given(self):
        text = "Use  `--fast`?\nSecond line, with | a pipe"
        code, _, err = self.ask("--option", "a", "--option", "b", "--recommend", "1", text=text)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["data"]["text"], text)

    def refused(self, *extra, text="q", actor=W, says=""):
        before = self.raw_records()
        code, out, err = self.ask(*extra, text=text, actor=actor)
        self.assertEqual(code, 2, (out, err))
        self.assertIn(says, err)
        self.assertEqual(self.raw_records(), before)

    def test_refusals_write_nothing(self):
        self.refused("--option", "only", "--recommend", "1", says="at least two options")
        self.refused("--option", "a", "--option", "a", "--recommend", "1", says="differ")
        self.refused("--option", "a", "--option", " ", "--recommend", "1", says="empty")
        self.refused("--option", "a", "--option", "b", "--recommend", "3", says="--recommend")
        self.refused("--option", "a", "--option", "b", "--recommend", "0", says="--recommend")
        self.refused("--option", "a", "--option", "b", "--recommend", "1", text="  ",
                     says="question text")

    def test_recommend_is_required(self):
        with self.assertRaises(SystemExit):
            self.ask("--option", "a", "--option", "b")

    def test_worker_of_another_task_is_refused(self):
        self.refused("--option", "a", "--option", "b", "--recommend", "1",
                     actor="worker:someone-else", says="not assigned")

    def test_subagent_is_refused(self):
        self.refused("--option", "a", "--option", "b", "--recommend", "1",
                     actor="subagent:helper", says="may not write")

    def test_refused_on_a_closed_task(self):
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "not needed"})
        self.refused("--option", "a", "--option", "b", "--recommend", "1")

    def test_unknown_task_is_refused(self):
        code, _, err = self.cli(["record", "question", "T9", "q", "--option", "a",
                                 "--option", "b", "--recommend", "1"], actor=W)
        self.assertEqual(code, 2, err)


class FoldKeepsTheOptions(hh.Base):
    """The small fold addition (AC7): options, recommendation and the answer time are kept."""

    def test_fold(self):
        self.cli(["record", "question", "T1", "Which?", "--option", "a", "--option", "b",
                  "--recommend", "2"], actor=W)
        q = self.state()["questions"]["1"]
        self.assertEqual((q["options"], q["recommendation"], q["answered"]),
                         (["a", "b"], "b", False))
        self.assertIsNone(q["answered_ts"])
        self.cli(["record", "answer", "T1", "1", "b"], actor=M)
        q = self.state()["questions"]["1"]
        self.assertEqual(q["answered_ts"], self.events()[-1]["ts"])

    def test_old_events_without_options_still_fold(self):
        ops.append(self.w, "T1", "question.asked", {"n": 1, "text": "old"})
        q = self.state()["questions"]["1"]
        self.assertEqual((q["options"], q["recommendation"]), ([], None))

    def test_malformed_options_do_not_break_the_fold(self):
        for i, bad in enumerate((5, "ab", None), 1):
            ops.append(self.w, "T1", "question.asked", {"n": i, "text": "odd", "options": bad})
            self.assertEqual(self.state()["questions"][str(i)]["options"], [])
        _, shown, _ = self.cli(["task", "show", "T1"], actor=W)
        self.assertIn("- Q1: odd — open", shown)


class LimitsAndOptions(hh.Base):
    """Review N2 (length limits) and N3 (options compared after trimming and collapsing spaces)."""

    def ask(self, text="q", options=("a", "b"), actor=W):
        argv = ["record", "question", "T1", text]
        for o in options:
            argv += ["--option", o]
        return self.cli(argv + ["--recommend", "1"], actor=actor)

    def refused(self, says, **kw):
        before = self.raw_records()
        code, out, err = self.ask(**kw)
        self.assertEqual(code, 2, (out, err))
        self.assertIn(says, err)
        self.assertEqual(self.raw_records(), before)

    def test_question_text_limit(self):
        from flowbook.record_kinds import question
        self.assertEqual(question.TEXT_MAX, 2000)
        code, _, err = self.ask(text="x" * 2000)
        self.assertEqual(code, 0, err)
        self.refused("the question text is 2001 characters; the limit is 2000", text="x" * 2001)

    def test_option_limit(self):
        from flowbook.record_kinds import question
        self.assertEqual(question.OPTION_MAX, 300)
        code, _, err = self.ask(options=("y" * 300, "b"))
        self.assertEqual(code, 0, err)
        self.refused("option 1 is 301 characters; the limit is 300", options=("y" * 301, "b"))

    def test_number_of_options_limit(self):
        from flowbook.record_kinds import question
        self.assertEqual(question.OPTIONS_MAX, 10)
        code, _, err = self.ask(options=[str(i) for i in range(10)])
        self.assertEqual(code, 0, err)
        self.refused("at most 10 options", options=[str(i) for i in range(11)])

    def test_options_differing_only_in_spaces_are_refused(self):
        self.refused("the options must differ", options=("a", "a "))
        self.refused("the options must differ", options=("keep  it", " keep it"))
        self.refused("the options must differ", options=("a b", "a\tb"))
        self.refused("an option is empty", options=("a", "\t \n"))

    def test_options_are_stored_as_given(self):
        code, _, err = self.ask(options=(" a ", "b"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.events()[-1]["data"]["options"], [" a ", "b"])

    def test_output_is_shown_safely(self):
        code, out, err = self.ask(options=("b\x1b[31m\nx", "c"))
        self.assertEqual(code, 0, err)
        self.assertNotIn("\x1b", out)
        self.assertIn("b\\x1b[31m x", out)
