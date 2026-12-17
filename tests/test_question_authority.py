"""T17 AC2, AC4: who may record an answer (spec §3.4, §7.1).

(a) the human answers through the human channel; (b) the manager relays the human's words,
recorded `relayed: true` and kept word for word; (c) an agent cannot record an answer as the
human's. One test class per case; (c) lists every refusal."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import ops  # noqa: E402
from flowbook.machine import Refused  # noqa: E402

W = "worker:fb-w1"
M = "manager:mgr"


class _Asked(hh.Base):
    def setUp(self):
        super().setUp()
        code, _, err = self.cli(["record", "question", "T1", "Keep the old column order?",
                                 "--option", "yes", "--option", "no", "--recommend", "1"],
                                actor=W)
        self.assertEqual(code, 0, err)

    def answers(self):
        return [e for e in self.events() if e["type"] == "question.answered"]


class HumanChannel(_Asked):
    """(a) `flowbook human answer` on the human's terminal: relayed false, actor human."""

    def test_human_answer_on_tty(self):
        code, _, err = self.human("answer", "T1", "1", "no,", "use", "the", "new", "order")
        self.assertEqual(code, 0, err)
        (ev,) = self.answers()
        self.assertEqual((ev["actor"]["kind"], ev["channel"]), ("human", "tty"))
        self.assertEqual(ev["data"], {"n": 1, "answer": "no, use the new order",
                                      "relayed": False})
        q = self.state()["questions"]["1"]
        self.assertEqual((q["answered"], q["relayed"]), (True, False))


class HumanCode(_Asked):
    """(a) the same through a one-time code: the manager types the human's code; the event is
    the human's (channel `code`), not relayed."""

    NOTIFY = True

    def test_code_channel(self):
        code, _, err = self.request("answer", "T1", "1", "yes")
        self.assertEqual(code, 0, err)
        (c,) = self.codes()
        code, _, err = self.human("answer", "T1", "1", "yes", code=c, actor=M)
        self.assertEqual(code, 0, err)
        (ev,) = self.answers()
        self.assertEqual((ev["actor"]["kind"], ev["channel"], ev["data"]["relayed"]),
                         ("human", "code", False))


class ManagerRelay(_Asked):
    """(b) `flowbook record answer`: the manager relays; the words are kept exactly."""

    WORDS = '  No -- keep the NEW order,\tplease. "Bart"  '

    def test_relayed_and_word_for_word(self):
        code, out, err = self.cli(["record", "answer", "T1", "1", self.WORDS], actor=M)
        self.assertEqual(code, 0, err)
        (ev,) = self.answers()
        self.assertEqual(ev["actor"], h.MANAGER)
        self.assertEqual(ev["channel"], "agent")
        self.assertEqual(ev["data"], {"n": 1, "answer": self.WORDS, "relayed": True})
        self.assertIn("relayed", out)
        self.assertIn("not proof", out)
        q = self.state()["questions"]["1"]
        self.assertEqual((q["answered"], q["answer"], q["relayed"]), (True, self.WORDS, True))

    def test_marked_relayed_in_task_show_and_brief(self):
        self.cli(["stage", "start", "T1"], actor=W)
        self.cli(["record", "answer", "T1", "1", "yes"], actor=M)
        _, shown, _ = self.cli(["task", "show", "T1"], actor=W)
        self.assertIn("(relayed)", shown)
        _, brief, _ = self.cli(["stage", "start", "T1", "--again"], actor=W)
        self.assertIn("- Q1: Keep the old column order? — relayed by the manager (not proof): yes\n", brief)

    def test_words_must_be_one_argument(self):
        with self.assertRaises(SystemExit):
            self.cli(["record", "answer", "T1", "1", "two", "words"], actor=M)

    def test_empty_answer_refused(self):
        before = self.raw_records()
        code, _, err = self.cli(["record", "answer", "T1", "1", "   "], actor=M)
        self.assertEqual(code, 2, err)
        self.assertEqual(self.raw_records(), before)

    def test_unknown_or_answered_question_refused(self):
        code, _, err = self.cli(["record", "answer", "T1", "5", "yes"], actor=M)
        self.assertEqual(code, 2, err)
        self.assertIn("not open", err)
        self.cli(["record", "answer", "T1", "1", "yes"], actor=M)
        code, _, err = self.cli(["record", "answer", "T1", "1", "no"], actor=M)
        self.assertEqual(code, 2, err)
        code, _, err = self.human("answer", "T1", "1", "no")
        self.assertEqual(code, 2, err)
        self.assertEqual(len(self.answers()), 1)


class AgentCannotAnswerAsHuman(_Asked):
    """(c) every way an agent might record an answer as the human's is refused; nothing written."""

    def assert_unchanged(self, before):
        self.assertEqual(self.raw_records(), before)
        self.assertFalse(self.state()["questions"]["1"]["answered"])

    def test_worker_record_answer_refused(self):
        before = self.raw_records()
        code, _, err = self.cli(["record", "answer", "T1", "1", "yes"], actor=W)
        self.assertEqual(code, 2, err)
        self.assertIn("may not write", err)
        self.assert_unchanged(before)

    def test_subagent_record_answer_refused(self):
        before = self.raw_records()
        code, _, err = self.cli(["record", "answer", "T1", "1", "yes"], actor="subagent:s1")
        self.assertEqual(code, 2, err)
        self.assert_unchanged(before)

    def test_human_verb_refused_in_an_agent_session(self):
        for actor in (W, M):
            before = self.raw_records()
            code, _, err = self.human("answer", "T1", "1", "yes", actor=actor)
            self.assertEqual(code, 2, err)
            self.assertIn("agent session", err)
            self.assert_unchanged(before)

    def test_human_verb_refused_without_a_terminal(self):
        before = self.raw_records()
        code, _, err = self.human("answer", "T1", "1", "yes", isatty=False)
        self.assertEqual(code, 2, err)
        self.assert_unchanged(before)

    def test_unrelayed_answer_on_the_agent_channel_refused(self):
        """Below the CLI: no agent may write `relayed: false` (or leave it out)."""
        for c in (self.w, self.m):
            for data in ({"n": 1, "answer": "yes", "relayed": False}, {"n": 1, "answer": "yes"}):
                before = self.raw_records()
                with self.assertRaises(Refused):
                    ops.append(c, "T1", "question.answered", data)
                self.assert_unchanged(before)

    def test_worker_relayed_answer_refused(self):
        before = self.raw_records()
        with self.assertRaises(Refused):
            ops.append(self.w, "T1", "question.answered",
                       {"n": 1, "answer": "yes", "relayed": True})
        self.assert_unchanged(before)

    def test_human_actor_on_the_agent_channel_refused(self):
        before = self.raw_records()
        fake = h.ctx(self.root, self.cfg, h.HUMAN, channel="agent")
        with self.assertRaises(Refused):
            ops.append(fake, "T1", "question.answered", {"n": 1, "answer": "yes",
                                                         "relayed": False})
        self.assert_unchanged(before)


class AnswerLimit(_Asked):
    """Review N2: a relayed answer is at most 4000 characters."""

    def test_limit(self):
        from flowbook.record_kinds import answer
        self.assertEqual(answer.ANSWER_MAX, 4000)
        before = self.raw_records()
        code, _, err = self.cli(["record", "answer", "T1", "1", "z" * 4001], actor=M)
        self.assertEqual(code, 2, err)
        self.assertIn("the answer is 4001 characters; the limit is 4000", err)
        self.assertEqual(self.raw_records(), before)
        code, _, err = self.cli(["record", "answer", "T1", "1", "z" * 4000], actor=M)
        self.assertEqual(code, 0, err)
