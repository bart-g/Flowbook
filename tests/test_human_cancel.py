"""T07 AC4: the cancel batch (Bart's decision M1-1, option A).

The CLI may write `attempt.aborted` and `outbox.withdrawn`, but only inside a cancel batch. The
first two tests are the T06 reviewer's probe `p1_cancel.py` (B3): before T07 both were refused.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import machine as M  # noqa: E402
from flowbook import ops, outbox  # noqa: E402


class CancelBatch(hh.Base):
    def draft(self, name, text):
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
        return outbox.add(self.m, "T1", name, "change-request-comment")

    def tail_batch(self):
        evs = self.events()
        b = evs[-1].get("batch")
        return evs[b["first"] - 1:] if b else evs[-1:]

    def test_p1_cancel_while_running(self):
        """Probe p1, case 1: the task is running; the human cancels."""
        ops.stage_start(self.w, "T1")
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        st = self.state()
        self.assertEqual((st["state"], st["resolution"]), ("closed", "cancelled"))
        batch = self.tail_batch()
        self.assertEqual([e["type"] for e in batch], ["attempt.aborted", "task.cancelled"])
        abort = batch[0]
        self.assertEqual(abort["actor"], E.CLI_ACTOR)
        self.assertEqual(abort["data"], {"stage": "understand", "attempt": 1,
                                         "reason": "cancelled"})
        self.assertEqual((batch[1]["actor"]["kind"], batch[1]["channel"]), ("human", "tty"))

    def test_p1_cancel_with_a_draft(self):
        """Probe p1, case 2: a draft is open (one drafted, one approved); the human cancels."""
        self.draft("a.md", "one\n")
        self.draft("b.md", "two\n")
        outbox.approve(self.hu, "T1", ["2"])
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        batch = self.tail_batch()
        self.assertEqual([e["type"] for e in batch],
                         ["outbox.withdrawn", "outbox.withdrawn", "task.cancelled"])
        self.assertEqual([e["data"]["n"] for e in batch[:2]], [1, 2])
        self.assertTrue(all(e["actor"] == E.CLI_ACTOR for e in batch[:2]))
        st = self.state()
        self.assertEqual({k: o["state"] for k, o in st["outbox"].items()},
                         {"1": "withdrawn", "2": "withdrawn"})

    def test_p1_cancel_in_gate_still_works(self):
        self.to_plan_gate()
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        self.assertEqual([e["type"] for e in self.tail_batch()],
                         ["gate.withdrawn", "task.cancelled"])

    def test_cancel_blocked_attempt_with_gate_and_draft(self):
        ops.stage_start(self.w, "T1")
        ops.append(self.w, "T1", "question.asked", {"n": 1, "text": "q", "options": [],
                                                    "recommendation": ""})
        ops.stage_block(self.w, "T1", "need an answer", [1])
        self.draft("a.md", "one\n")
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        self.assertEqual([e["type"] for e in self.tail_batch()],
                         ["attempt.aborted", "outbox.withdrawn", "task.cancelled"])

    # ------------------------------------------------------------ never outside a cancel batch

    def plan_alone(self, events):
        st = self.state()
        return M.plan(st, events, self.m.records.load_snapshot, ops._env(self.m, "T1", st))

    def cli_ev(self, t, data):
        return {"type": t, "actor": dict(E.CLI_ACTOR), "channel": "agent", "data": data}

    def test_cli_cannot_abort_an_attempt_outside_a_cancel_batch(self):
        ops.stage_start(self.w, "T1")
        with self.assertRaisesRegex(M.Refused, "cancel"):
            self.plan_alone([self.cli_ev("attempt.aborted", {"stage": "understand", "attempt": 1,
                                                             "reason": "cancelled"})])
        with self.assertRaises(M.Refused):   # a batch with other events is not a cancel batch
            self.plan_alone([self.cli_ev("attempt.aborted", {"stage": "understand", "attempt": 1,
                                                             "reason": "x"}),
                             {"type": "note.added", "actor": dict(h.MANAGER), "channel": "agent",
                              "data": {"kind": "note", "text": "t"}}])
        self.assertEqual(self.state()["state"], "running")

    def test_cli_cannot_withdraw_a_draft_outside_a_cancel_batch(self):
        self.draft("a.md", "one\n")
        with self.assertRaisesRegex(M.Refused, "cancel"):
            self.plan_alone([self.cli_ev("outbox.withdrawn", {"n": 1, "reason": "x"})])
        self.assertEqual(self.state()["outbox"]["1"]["state"], "drafted")

    def test_manager_abort_and_withdraw_still_work(self):
        ops.stage_start(self.w, "T1")
        ops.attempt_abort(self.m, "T1", reason="worker_lost")
        self.assertEqual(self.state()["state"], "ready")
        self.draft("a.md", "one\n")
        ops.append(self.m, "T1", "outbox.withdrawn", {"n": 1, "reason": "not needed"})
        self.assertEqual(self.state()["outbox"]["1"]["state"], "withdrawn")

    def test_fold_refuses_a_cli_abort_outside_a_cancel_batch(self):
        """A record with a `cli` abort that no cancel follows is an illegal transition (C3)."""
        ops.stage_start(self.w, "T1")
        evs = self.events()
        forged = E.seal({"v": 1, "seq": len(evs) + 1, "ts": "2026-12-11T10:00:00Z", "task": "T1",
                         "type": "attempt.aborted", "actor": dict(E.CLI_ACTOR),
                         "channel": "agent",
                         "data": {"stage": "understand", "attempt": 1, "reason": "x"}},
                        evs[-1]["hash"])
        with self.assertRaisesRegex(M.Refused, "cancel"):
            M.fold(evs + [forged], self.m.records.load_snapshot)

    def forge(self, evs, data, batch):
        ev = {"v": 1, "seq": len(evs) + 1, "ts": "2026-12-11T10:00:00Z", "task": "T1",
              "type": "attempt.aborted", "actor": dict(E.CLI_ACTOR), "channel": "agent",
              "data": data}
        if batch is not None:
            ev["batch"] = batch
        return E.seal(ev, evs[-1]["hash"])

    def test_fold_refuses_a_batch_field_copied_from_an_old_cancel(self):
        """Review N1: after a reopen and a new start, a `cli` abort that copies the `batch` of
        the earlier cancel batch is refused, and C3 reports it."""
        ops.stage_start(self.w, "T1")
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        old = self.events()[-1]["batch"]
        ops.append(self.hu, "T1", "task.reopened", {"round": 2, "entry_stage": "understand",
                                                    "repos": self.repos, "reason": "again"})
        ops.stage_start(self.w, "T1")
        evs = self.events()
        forged = self.forge(evs, {"stage": "understand", "attempt": 2, "reason": "x"}, old)
        with self.assertRaisesRegex(M.Refused, "batch"):
            M.fold(evs + [forged], self.m.records.load_snapshot)

    def test_fold_refuses_a_batch_whose_members_do_not_match_first_and_n(self):
        ops.stage_start(self.w, "T1")
        evs = self.events()
        n = len(evs) + 1
        for batch in ({"first": n - 1, "n": 2}, {"first": n, "n": 1}, {"first": 1, "n": 9}):
            with self.subTest(batch=batch):
                note = E.seal({"v": 1, "seq": n, "ts": "2026-12-11T10:00:00Z", "task": "T1",
                               "type": "note.added", "actor": dict(h.MANAGER),
                               "channel": "agent", "data": {"kind": "note", "text": "t"},
                               "batch": batch}, evs[-1]["hash"])
                with self.assertRaisesRegex(M.Refused, "batch"):
                    M.fold(evs + [note], self.m.records.load_snapshot)

    def test_fold_accepts_the_recorded_cancel_batch(self):
        ops.stage_start(self.w, "T1")
        ops.append(self.hu, "T1", "task.cancelled", {"reason": "x"})
        st = M.fold(self.events(), self.m.records.load_snapshot)
        self.assertEqual(st["state"], "closed")


if __name__ == "__main__":
    unittest.main()
