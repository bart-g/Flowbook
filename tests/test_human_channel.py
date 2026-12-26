"""T07 AC3, AC5: the tty channel (spec §7.2), the human-only list (§7.1), C4 (§10), and "no flag
or environment variable alone may produce a human-only event"."""

import os
import pwd
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import channel, humanonly, invariants  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook.machine import Refused  # noqa: E402


class TtyCheck(unittest.TestCase):
    def check(self, term, env=None, isatty=True, timeout=120):
        with mock.patch.dict(os.environ, env or {}, clear=False), \
                mock.patch.object(channel, "_stdin_is_terminal", lambda: isatty), \
                mock.patch.object(channel, "_open_tty", lambda: term):
            for k in ("FLOWBOOK_ACTOR", "FLOWBOOK_AGENT"):
                if k not in (env or {}):
                    os.environ.pop(k, None)
            return channel.tty_check("T1: gate plan, answer yes", timeout)

    def test_typed_challenge_gives_the_os_user(self):
        term = hh.FakeTerminal()
        actor = self.check(term)
        self.assertEqual(actor, {"kind": "human", "id": pwd.getpwuid(os.getuid()).pw_name})
        text = term.text()
        self.assertIn("T1: gate plan, answer yes", text)       # the human sees what is approved
        self.assertLess(text.index("gate plan"), text.index("Type "))
        self.assertTrue(term.closed)

    def test_agent_variables_refuse_even_when_empty(self):
        for env in ({"FLOWBOOK_AGENT": "1"}, {"FLOWBOOK_ACTOR": "manager:mgr"},
                    {"FLOWBOOK_ACTOR": ""}, {"FLOWBOOK_AGENT": ""}):
            with self.subTest(env=env):
                term = hh.FakeTerminal()
                with self.assertRaisesRegex(Refused, "human channel"):
                    self.check(term, env)
                self.assertEqual(term.written, [])            # no challenge was shown

    def test_stdin_not_a_terminal_refuses(self):
        with self.assertRaisesRegex(Refused, "human channel"):
            self.check(hh.FakeTerminal(), isatty=False)

    def test_dev_tty_that_does_not_open_refuses(self):
        def boom():
            raise OSError("no tty")
        with mock.patch.object(channel, "_stdin_is_terminal", lambda: True), \
                mock.patch.object(channel, "_open_tty", boom), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLOWBOOK_ACTOR", None)
            os.environ.pop("FLOWBOOK_AGENT", None)
            with self.assertRaisesRegex(Refused, "/dev/tty"):
                channel.tty_check("x", 120)

    def test_wrong_text_and_timeout_refuse(self):
        for answer in ("", "yes", "y", "ABCDEF", None, lambda c: c.lower()[:-1]):
            with self.subTest(answer=answer):
                with self.assertRaises(Refused):
                    self.check(hh.FakeTerminal(answer))

    def test_lower_case_and_spaces_are_accepted(self):
        self.check(hh.FakeTerminal(lambda c: f"  {c.lower()} \n"))

    def test_challenge_is_fresh_six_characters_without_look_alikes(self):
        seen = {channel.make_challenge() for _ in range(200)}
        self.assertGreater(len(seen), 190)
        for c in seen:
            self.assertEqual(len(c), 6)
            self.assertFalse(set(c) & set("O0I1L"), c)

    def test_timeout_comes_from_config(self):
        got = {}

        class Term(hh.FakeTerminal):
            def read_line(self, timeout):
                got["t"] = timeout
                return None
        with self.assertRaisesRegex(Refused, "120|time"):
            self.check(Term(), timeout=7)
        self.assertEqual(got["t"], 7)


class Codes(unittest.TestCase):
    def test_code_has_79_bits_and_groups_of_four(self):
        code = channel.make_code()
        self.assertRegex(code, r"^[A-Z2-9]{4}(-[A-Z2-9]{4}){3}$")
        self.assertEqual(len(set(channel.ALPHABET)), len(channel.ALPHABET))
        self.assertGreaterEqual(len(channel.ALPHABET) ** 16, 2 ** 79)
        self.assertFalse(set(channel.ALPHABET) & set("O0I1L"))

    def test_typed_forms_hash_the_same(self):
        code = channel.make_code()
        sha = channel.code_sha256(code)
        for typed in (code.lower(), code.replace("-", ""), " " + code.replace("-", " ") + " "):
            self.assertEqual(channel.code_sha256(typed), sha)


class Layout(unittest.TestCase):
    def test_record_approval_does_not_import_from_a_verb(self):
        """Review N6: shared helpers live outside `flowbook/verbs/`."""
        import flowbook.record_kinds.approval as approval
        with open(approval.__file__) as f:
            self.assertNotIn("verbs", f.read())


class HumanOnlyList(unittest.TestCase):
    def test_list_is_spec_7_1(self):
        self.assertEqual(humanonly.HUMAN_ONLY, {
            "gate.answered", "level.lowered", "outbox.approved", "task.cancelled",
            "task.retyped", "task.reopened", "task.criteria_changed", "task.config_migrated"})
        h_only = {t for t, who in E.CATALOGUE.items() if who == ("H",)}
        self.assertEqual(humanonly.HUMAN_ONLY, h_only)

    def test_conditional_rows(self):
        f = humanonly.is_human_only
        self.assertTrue(f("task.closed", {"resolution": "superseded"}))
        self.assertFalse(f("task.closed", {"resolution": "done"}))
        self.assertTrue(f("question.answered", {"relayed": False}))
        self.assertTrue(f("question.answered", {}))
        self.assertFalse(f("question.answered", {"relayed": True}))
        self.assertFalse(f("note.added", {}))

    def test_actions_a_code_may_bind(self):
        self.assertIn("task.closed", humanonly.ACTIONS)
        self.assertIn("question.answered", humanonly.ACTIONS)
        self.assertIn("outbox.posted", humanonly.ACTIONS)
        self.assertNotIn("note.added", humanonly.ACTIONS)


def sealed(rows):
    out, prev = [], E.ZERO_HASH
    for i, (t, actor, ch, data, batch) in enumerate(rows, 1):
        ev = {"v": 1, "seq": i, "ts": "2026-12-11T10:00:00Z", "task": "T1", "type": t,
              "actor": actor, "channel": ch, "data": data}
        if batch:
            ev["batch"] = batch
        ev = E.seal(ev, prev)
        prev = ev["hash"]
        out.append(ev)
    return out


class C4(unittest.TestCase):
    HU = {"kind": "human", "id": "bart"}

    def test_human_only_event_on_agent_channel_is_reported(self):
        evs = sealed([("note.added", h.MANAGER, "agent", {}, None),
                      ("gate.answered", self.HU, "agent", {"gate": "plan"}, None),
                      ("question.answered", h.MANAGER, "agent", {"n": 1, "relayed": True}, None),
                      ("question.answered", h.MANAGER, "agent", {"n": 2}, None),
                      ("task.closed", self.HU, "tty", {"resolution": "superseded"}, None)])
        problems = humanonly.c4_problems(evs)
        self.assertEqual([seq for seq, _ in problems], [2, 4])

    def test_code_event_needs_code_used_in_its_batch(self):
        evs = sealed([("approval.code_issued", E.CLI_ACTOR, "agent",
                       {"action": "gate.answered", "code_sha256": "a" * 64,
                        "expires": "2026-12-11T11:00:00Z", "bound": {}}, None),
                      ("gate.answered", self.HU, "code", {"gate": "plan"},
                       {"first": 2, "n": 2}),
                      ("approval.code_used", E.CLI_ACTOR, "agent",
                       {"code_sha256": "a" * 64, "event_seq": 2}, {"first": 2, "n": 2}),
                      ("level.lowered", self.HU, "code", {}, None)])
        problems = humanonly.c4_problems(evs)
        self.assertEqual([seq for seq, _ in problems], [4])

    def test_invariants_run_c4(self):
        self.assertIsNotNone(invariants.CHECKS["C4"].run)
        self.assertEqual(invariants.CHECKS["C4"].waits_for, "")


class C4OnARecord(hh.Base):
    def test_clean_record_has_no_c4_problem(self):
        self.to_plan_gate()
        self.assertEqual(self.human("approve", "T1")[0], 0)
        self.assertEqual(invariants.check_c4(self.root, self.cfg), [])


class NoFlagOrVariableMakesAHumanEvent(hh.Base):
    """AC3: without the typed challenge or a valid code, nothing human-only is written."""

    TRIES = [
        {}, {"FLOWBOOK_ACTOR": "human:bart"}, {"FLOWBOOK_ACTOR": "manager:mgr"},
        {"FLOWBOOK_HUMAN": "1"}, {"FLOWBOOK_CHANNEL": "tty"}, {"FLOWBOOK_AGENT": ""},
    ]

    def test_no_terminal_no_event(self):
        self.to_plan_gate()
        before = self.raw_records()
        for env in self.TRIES:
            for argv in (["approve", "T1"], ["lower", "T1", "L1", "--reason", "x"],
                         ["cancel", "T1", "--reason", "x"]):
                with self.subTest(env=env, argv=argv):
                    code, _, err = self.human(*argv, env=env, isatty=False)
                    self.assertEqual(code, 2, err)
                    self.assertIn("human channel", err)
        self.assertEqual(self.raw_records(), before)

    def test_agent_variables_refuse_even_with_a_terminal(self):
        self.to_plan_gate()
        before = self.raw_records()
        for env in ({"FLOWBOOK_ACTOR": "worker:fb-w1"}, {"FLOWBOOK_AGENT": "1"}):
            with self.subTest(env=env):
                code, _, err = self.human("approve", "T1", env=env)
                self.assertEqual(code, 2, err)
        self.assertEqual(self.raw_records(), before)

    def test_made_up_code_is_refused(self):
        self.to_plan_gate()
        before = self.raw_records()
        code, _, err = self.human("approve", "T1", code="ABCD-EFGH-JKMN-PQRS",
                                  actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertEqual(self.raw_records(), before)

    def test_human_kinds_have_no_channel_or_actor_flag(self):
        from flowbook import cli
        parser = cli.build_parser()
        human = parser._subparsers._group_actions[0].choices["human"]
        kinds = human._subparsers._group_actions[0].choices
        self.assertEqual(sorted(kinds), sorted([
            "approve", "changes", "back", "lower", "post", "posted", "cancel", "retype", "reopen",
            "criteria", "migrate", "supersede", "answer"]))
        allowed = {"-h", "--help", "--code", "--comment", "--reason", "--level", "--entry",
                   "--criteria", "--repo", "--gate", "--ref"}
        for name, p in kinds.items():
            opts = {o for a in p._actions for o in a.option_strings}
            with self.subTest(kind=name):
                self.assertLessEqual(opts, allowed)

    def test_records_show_who_answered(self):
        self.to_plan_gate()
        code, _, err = self.human("approve", "T1")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual((ev["type"], ev["channel"]), ("gate.answered", "tty"))
        self.assertEqual(ev["actor"], {"kind": "human", "id": pwd.getpwuid(os.getuid()).pw_name})


if __name__ == "__main__":
    unittest.main()
