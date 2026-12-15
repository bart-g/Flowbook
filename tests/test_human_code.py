"""T07 AC2c, AC3: the `code` channel (spec §7.3). One code per answer; the notify message says
what the code approves; the code is used once, only for its bound action, arguments and stamp,
and only before expiry; `approval.code_used` follows in the same batch."""

import datetime
import hashlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import ops, outbox, stamp  # noqa: E402


def sha(code):
    return hashlib.sha256(code.replace("-", "").encode()).hexdigest()


class NoNotify(hh.Base):
    def test_without_notify_only_tty_exists(self):
        self.to_plan_gate()
        before = self.raw_records()
        code, out, err = self.request("approve", "T1")
        self.assertEqual(code, 2, err)
        self.assertIn("notify", err)
        code, _, err = self.human("approve", "T1", code="ABCD-EFGH-JKMN-PQRS", actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertEqual(self.raw_records(), before)
        self.assertNotIn("approval.code_issued", before)    # no codes at gate.requested either


class GateCodes(hh.Base):
    NOTIFY = True

    def setUp(self):
        super().setUp()
        self.to_plan_gate()

    def issued(self):
        return [e for e in self.events() if e["type"] == "approval.code_issued"]

    def test_gate_requested_issues_one_code_for_yes_and_one_for_changes(self):
        issued = self.issued()
        self.assertEqual([(e["data"]["action"], e["data"]["bound"]["answer"]) for e in issued],
                         [("gate.answered", "yes"), ("gate.answered", "changes")])
        req = [e for e in self.events() if e["type"] == "gate.requested"][-1]
        for e in issued:
            self.assertEqual(e["actor"], E.CLI_ACTOR)
            self.assertEqual(e["batch"], req["batch"])                  # same batch
            self.assertEqual(e["data"]["bound"]["stamp"], req["data"]["stamp"])
            self.assertEqual(e["data"]["bound"]["task"], "T1")
            self.assertEqual(e["data"]["bound"]["gate"], "plan")
        msgs = self.notified()
        self.assertEqual(len(msgs), 2)
        short = stamp.short(req["data"]["stamp"])
        for msg, answer in zip(msgs, ("yes", "changes")):
            for word in ("T1", "Example", "gate.answered", "gate: plan", f"answer: {answer}",
                         short, "expires"):
                self.assertIn(word, msg)
        codes = self.codes()
        self.assertEqual([sha(c) for c in codes], [e["data"]["code_sha256"] for e in issued])

    def test_code_never_reaches_records_or_output(self):
        records = self.raw_records()
        for c in self.codes():
            self.assertNotIn(c, records)
            self.assertNotIn(c.replace("-", ""), records)

    def test_yes_code_answers_yes_once_with_code_used_in_the_batch(self):
        yes, _ = self.codes()
        code, out, err = self.human("approve", "T1", code=yes, actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertNotIn(yes, out + err)
        evs = self.events()
        ans = next(e for e in evs if e["type"] == "gate.answered")
        used = evs[-1]
        self.assertEqual(used["type"], "approval.code_used")
        self.assertEqual(used["data"], {"code_sha256": sha(yes), "event_seq": ans["seq"]})
        self.assertEqual(used["batch"], ans["batch"])
        self.assertEqual(ans["channel"], "code")
        self.assertEqual(ans["actor"], {"kind": "human", "id": "bart-phone"})
        self.assertEqual(ans["data"]["answer"], "yes")
        self.assertEqual(self.state()["state"], "ready")
        # used once
        self.go()                                         # execute, then the code again
        code, _, err = self.human("approve", "T1", code=yes, actor="manager:mgr")
        self.assertEqual(code, 2)

    def test_one_code_per_answer(self):
        yes, changes = self.codes()
        before = self.raw_records()
        code, _, err = self.human("changes", "T1", code=yes, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertIn("approves", err)
        req = [e for e in self.events() if e["type"] == "gate.requested"][-1]
        self.assertIn(stamp.short(req["data"]["stamp"]), err)    # review N3: the code's stamp
        code, _, err = self.human("approve", "T1", code=changes, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertEqual(self.raw_records(), before)
        code, _, err = self.human("changes", "T1", code=changes, actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["cursor_stage"], "plan")

    def test_unused_code_of_an_earlier_request_is_refused(self):
        """Review S2: the human answers `changes`; the stage runs again and the gate is asked
        again. The `yes` code of the first request, never given, must not answer the new one."""
        yes1, changes1 = self.codes()
        code, _, err = self.human("changes", "T1", code=changes1, actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.go({"PLAN.md": "the plan"})                 # same content: the stamp is unchanged
        self.assertEqual(sorted(self.state()["pending"]), ["plan"])
        before = self.raw_records()
        code, _, err = self.human("approve", "T1", code=yes1, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertIn("earlier request", err)
        self.assertEqual(self.raw_records(), before)
        yes2 = self.codes()[-2]                          # the new request's own yes code
        code, _, err = self.human("approve", "T1", code=yes2, actor="manager:mgr")
        self.assertEqual(code, 0, err)

    def test_content_changed_after_the_code_was_issued_is_refused(self):
        yes, _ = self.codes()
        h.edit(self.root, "# changed after the gate")
        code, _, err = self.human("approve", "T1", code=yes, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertIn("stamp", err)
        self.assertEqual(self.state()["state"], "gate")

    def test_expired_code_is_refused(self):
        yes, _ = self.codes()
        later = (datetime.datetime.now(datetime.timezone.utc)
                 + datetime.timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with mock.patch.object(E, "now_ts", lambda: later):
            code, _, err = self.human("approve", "T1", code=yes, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertIn("expired", err)

    def test_code_of_another_task_is_refused(self):
        h.new_task(self.m, "T2", self.repos)
        yes, _ = self.codes()
        code, _, err = self.cli(["human", "approve", "T2", "--code", yes], actor="manager:mgr")
        self.assertEqual(code, 2, err)


class NoCodesWhenNothingIsWritten(hh.Base):
    NOTIFY = True

    def test_refused_write_sends_no_code(self):
        """Review finding R5: the data-rules scan refuses the stage end that would request the
        gate; no code is recorded, so none may be sent."""
        self.go()
        ops.stage_start(self.w, "T1")
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1,
                            {"PLAN.md": "token=" + "a1b2c3d4" * 6 + "\n"})
        with self.assertRaisesRegex(ops.Refused, "data rule"):
            ops.stage_done(self.w, "T1")
        self.assertEqual(self.notified(), [])
        self.assertNotIn("approval.code_issued", self.raw_records())


class RequestedCodes(hh.Base):
    NOTIFY = True
    LEVEL = "L3"

    def test_back_needs_its_own_request(self):
        self.to_plan_gate()
        code, out, err = self.request("back", "T1", "understand")
        self.assertEqual(code, 0, err)
        self.assertIn("bart-phone", out)
        back = self.codes()[-1]
        self.assertNotIn(back, out + err)
        msg = self.notified()[-1]
        for word in ("T1", "gate.answered", "answer: back", "back_to: understand"):
            self.assertIn(word, msg)
        ev = self.events()[-1]
        self.assertEqual((ev["type"], ev["actor"]), ("approval.code_issued", E.CLI_ACTOR))
        code, _, err = self.human("back", "T1", "plan", code=back, actor="manager:mgr")
        self.assertEqual(code, 2, err)                               # other args: refused
        code, _, err = self.human("back", "T1", "understand", code=back, actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["cursor_stage"], "understand")

    def test_lower_code_names_the_levels(self):
        code, _, err = self.request("lower", "T1", "L1", "--reason", "small")
        self.assertEqual(code, 0, err)
        self.assertIn("from: L3", self.notified()[-1])
        self.assertIn("to: L1", self.notified()[-1])
        lower = self.codes()[-1]
        code, _, err = self.human("lower", "T1", "L2", "--reason", "x", code=lower,
                                  actor="manager:mgr")
        self.assertEqual(code, 2, err)
        code, _, err = self.human("lower", "T1", "L1", "--reason", "x", code=lower,
                                  actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["level"], "L1")

    def test_post_code_names_drafts_and_hashes_and_a_changed_draft_is_refused(self):
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d)
        for name, text in (("a.md", "one\n"), ("b.md", "two\n"), ("c.md", "three\n")):
            with open(os.path.join(d, name), "w") as f:
                f.write(text)
            outbox.add(self.m, "T1", name, "change-request-comment")
        code, _, err = self.request("post", "T1", "1", "3")
        self.assertEqual(code, 0, err)
        msg = self.notified()[-1]
        self.assertIn("outbox.approved", msg)
        self.assertIn(hashlib.sha256(b"one\n").hexdigest()[:12], msg)
        self.assertIn(hashlib.sha256(b"three\n").hexdigest()[:12], msg)
        post = self.codes()[-1]
        with open(os.path.join(self.root, ".flowbook/records/tasks/T1/outbox/3.md"), "a") as f:
            f.write("edited\n")
        code, _, err = self.human("post", "T1", "1", "3", code=post, actor="manager:mgr")
        self.assertEqual(code, 2, err)
        self.assertEqual(self.state()["outbox"]["1"]["state"], "drafted")

    def test_cancel_and_supersede_codes_are_not_bound_to_the_stamp(self):
        """M1-7: a cancel code still works after the worker edits the worktree."""
        for argv in (["cancel", "T1", "--reason", "stop"],
                     ["supersede", "T1", "T9", "--reason", "replaced"]):
            with self.subTest(argv=argv[0]):
                if argv[0] == "supersede":
                    h.new_task(self.m, "T1b", self.repos)
                    argv = [argv[0], "T1b"] + argv[2:]
                code, _, err = self.request(*argv)
                self.assertEqual(code, 0, err)
                issued = self.events(argv[1])[-1]
                self.assertIsNone(issued["data"]["bound"]["stamp"])
                self.assertIn("not bound", self.notified()[-1])
                h.edit(self.root, f"# the worker goes on editing ({argv[0]})")
                code, _, err = self.human(*argv, code=self.codes()[-1], actor="manager:mgr")
                self.assertEqual(code, 0, err)
                self.assertEqual(self.state(argv[1])["state"], "closed")

    def test_cancel_at_the_terminal_survives_an_edit_while_typing(self):
        ops.stage_start(self.w, "T1")

        def typed(challenge):
            h.edit(self.root, "# edited while the human types")
            return challenge
        code, _, err = self.human("cancel", "T1", "--reason", "stop",
                                  term=hh.FakeTerminal(typed))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["resolution"], "cancelled")

    def test_cancel_or_supersede_code_issued_before_a_reopen_is_refused(self):
        """M1-9 (review R2-N1): a code is issued, the human cancels at the terminal instead,
        then reopens; the old, unused code no longer closes the task."""
        for argv in (["cancel", "T1", "--reason", "stop"],
                     ["supersede", "T1", "T9", "--reason", "replaced"]):
            with self.subTest(argv=argv[0]):
                code, _, err = self.request(*argv)
                self.assertEqual(code, 0, err)
                old = self.codes()[-1]
                code, _, err = self.human("cancel", "T1", "--reason", "tty")
                self.assertEqual(code, 0, err)
                code, _, err = self.human("reopen", "T1", "--reason", "again")
                self.assertEqual(code, 0, err)
                code, _, err = self.human(*argv, code=old, actor="manager:mgr")
                self.assertEqual(code, 2, err)
                self.assertIn("reopen", err)
                self.assertNotEqual(self.state()["state"], "closed")
                code, _, err = self.request(*argv)      # a code issued after the reopen works
                self.assertEqual(code, 0, err)
                code, _, err = self.human(*argv, code=self.codes()[-1], actor="manager:mgr")
                self.assertEqual(code, 0, err)
                self.assertEqual(self.state()["state"], "closed")
                if argv[0] == "cancel":     # a superseded task is not reopened (§8.6)
                    code, _, err = self.human("reopen", "T1", "--reason", "next subtest")
                    self.assertEqual(code, 0, err)

    def test_other_requested_codes_stay_bound_to_the_stamp(self):
        code, _, err = self.request("lower", "T1", "L1", "--reason", "x")
        self.assertEqual(code, 0, err)
        self.assertIsNotNone(self.events()[-1]["data"]["bound"]["stamp"])

    def test_request_works_in_closed(self):
        ops_cancel = self.human("cancel", "T1", "--reason", "x")
        self.assertEqual(ops_cancel[0], 0, ops_cancel[2])
        code, _, err = self.request("reopen", "T1", "--reason", "again")
        self.assertEqual(code, 0, err)
        code, _, err = self.human("reopen", "T1", "--reason", "again", code=self.codes()[-1],
                                  actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["state"], "ready")

    def test_request_for_a_non_human_action_does_not_exist(self):
        with self.assertRaises(SystemExit):
            self.request("note", "T1")


if __name__ == "__main__":
    unittest.main()
