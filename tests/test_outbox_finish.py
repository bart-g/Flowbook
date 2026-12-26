"""DRF (decision M2-24): `flowbook human posted` writes `outbox.posted`, `flowbook record withdraw`
writes `outbox.withdrawn` (spec §3.4, §7.1, §8.9). After the last open draft is posted or withdrawn
the task can close as done. Everything runs through the real parser; the terminal is a fake one."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import invariants, ops, outbox  # noqa: E402
from flowbook.hooks import rule_human  # noqa: E402
from flowbook.machine import Refused  # noqa: E402
from test_record_kill import kill_at, spawn  # noqa: E402

MANAGER, WORKER = "manager:mgr", "worker:fb-w1"


class Base(hh.Base):
    LEVEL = "L1"

    def draft(self, text="hello\n"):
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "c.md"), "w") as f:
            f.write(text)
        return outbox.add(self.w, "T1", "c.md", "change-request-comment")["data"]

    def approved(self):
        d = self.draft()
        self.ok(self.human("post", "T1", str(d["n"])))
        return d

    def ok(self, result):
        self.assertEqual(result[0], 0, result[2])
        return result[1]

    def refused(self, result, *words):
        """Exit 2, the reason on stderr, and nothing written since `self.before`."""
        self.assertEqual(result[0], 2, result[1] + result[2])
        for w in words:
            self.assertIn(w, result[2])
        self.assertEqual(self.raw_records(), self.before)

    def mark(self):
        self.before = self.raw_records()

    def posted(self, n="1", ref="cr-1#c7", **kw):
        return self.human("posted", "T1", n, "--ref", ref, **kw)

    def withdraw(self, n="1", reason="not needed", actor=WORKER):
        return self.cli(["record", "withdraw", "T1", n, "--reason", reason], actor=actor)

    def edit_record(self, n=1):
        with open(os.path.join(self.root, f".flowbook/records/tasks/T1/outbox/{n}.md"), "a") as f:
            f.write("edited\n")

    def states(self):
        return {int(n): o["state"] for n, o in self.state()["outbox"].items()}


class Posted(Base):
    def test_writes_n_sha256_and_ref_as_the_human(self):
        d = self.approved()
        self.ok(self.posted())
        ev = self.events()[-1]
        self.assertEqual((ev["type"], ev["channel"], ev["actor"]["kind"]),
                         ("outbox.posted", "tty", "human"))
        self.assertEqual(ev["data"], {"n": 1, "sha256": d["sha256"], "ref": "cr-1#c7"})
        self.assertEqual(self.states(), {1: "posted"})
        for shown in ("outbox.posted", "n: 1", "ref: cr-1#c7", d["sha256"]):
            self.assertIn(shown, self.term.text())

    def test_refused_unless_approved(self):
        self.draft()
        self.mark()
        self.refused(self.posted(), "not approved")                      # drafted
        self.refused(self.posted("2"), "not approved")                   # unknown
        self.assertNotIn("Type ", self.term.text())                      # before the challenge
        self.ok(self.withdraw())
        self.mark()
        self.refused(self.posted(), "not approved")                      # withdrawn

    def test_refused_twice(self):
        self.approved()
        self.ok(self.posted())
        self.mark()
        self.refused(self.posted(), "not approved")

    def test_refused_when_the_file_changed_or_is_gone(self):
        self.approved()
        self.edit_record()
        self.mark()
        self.refused(self.posted(), "changed since it was approved")
        os.remove(os.path.join(self.root, ".flowbook/records/tasks/T1/outbox/1.md"))
        self.refused(self.posted(), "changed since it was approved")

    def test_refused_when_the_file_changes_during_the_challenge(self):
        self.approved()
        self.mark()

        def answer(challenge):
            self.edit_record()
            return challenge
        self.refused(self.posted(term=hh.FakeTerminal(answer)), "changed since it was approved")

    def test_bad_number_or_ref_is_refused(self):
        self.approved()
        self.mark()
        for n in ("0", "x", "01"):
            self.refused(self.posted(n), "not a draft number")
        for ref in ("", "  ", "a\n  ref: b", "a\x1b[2K"):
            with self.subTest(ref=ref):
                self.refused(self.posted(ref=ref), "ref")

    def test_an_agent_cannot_post_on_its_own_word(self):
        d = self.approved()
        self.mark()
        for actor in (MANAGER, WORKER):
            with self.subTest(actor=actor):
                self.refused(self.posted(actor=actor), "agent session")
        self.refused(self.posted(isatty=False), "not a terminal")
        self.refused(self.posted(term=hh.FakeTerminal("WRONG1")), "does not match")
        for ctx in (self.m, self.w):                 # below the verb, the machine refuses too
            with self.assertRaises(Refused):
                ops.append(ctx, "T1", "outbox.posted",
                           {"n": 1, "sha256": d["sha256"], "ref": "x"})
        self.assertEqual(self.raw_records(), self.before)

    def test_the_hook_denies_it_without_a_code(self):
        argv = ["flowbook", "human", "posted", "T1", "1", "--ref", "x"]
        self.assertIsNotNone(rule_human.check_argv(argv))
        self.assertIsNone(rule_human.check_argv(argv + ["--code", "ABCD-EFGH-JKMN-PQRS"]))


class PostedByCode(Base):
    NOTIFY = True

    def test_a_code_works_once_for_its_own_draft_and_ref(self):
        self.approved()
        self.ok(self.request("posted", "T1", "1", "--ref", "cr-1"))
        self.assertIn("ref: cr-1", self.notified()[-1])
        code = self.codes()[-1]
        self.mark()
        self.refused(self.posted(ref="cr-2", code=code, actor=MANAGER), "something else")
        self.ok(self.posted(ref="cr-1", code=code, actor=MANAGER))
        self.assertEqual([(e["type"], e["channel"]) for e in self.events()[-2:]],
                         [("outbox.posted", "code"), ("approval.code_used", "agent")])
        self.assertEqual(self.states(), {1: "posted"})
        self.assertEqual([str(p) for p in invariants.check_c4(self.root, self.cfg)], [])

    def test_an_approval_code_does_not_mark_as_posted(self):
        self.draft()
        self.ok(self.request("post", "T1", "1"))
        code = self.codes()[-1]
        self.ok(self.human("post", "T1", "1"))                           # approved on the tty
        self.mark()
        self.refused(self.posted(code=code, actor=MANAGER), "something else")


class Withdrawn(Base):
    def test_from_drafted_and_from_approved(self):
        self.draft()
        self.approved()                                                  # draft 2
        self.ok(self.withdraw("1"))
        self.assertEqual(self.events()[-1]["data"], {"n": 1, "reason": "not needed"})
        self.assertEqual(self.events()[-1]["actor"]["kind"], "worker")
        self.ok(self.withdraw("2", actor=MANAGER))
        self.assertEqual(self.states(), {1: "withdrawn", 2: "withdrawn"})
        self.assertEqual(self.draft()["n"], 3)                           # never reused

    def test_refused_for_posted_withdrawn_and_unknown(self):
        self.approved()
        self.ok(self.posted())
        self.draft()
        self.ok(self.withdraw("2"))
        self.mark()
        for n in ("1", "2", "3"):
            with self.subTest(n=n):
                self.refused(self.withdraw(n), "cannot be withdrawn")

    def test_bad_input_and_wrong_actor_are_refused(self):
        self.draft()
        self.mark()
        self.refused(self.withdraw("x"), "not a draft number")
        self.refused(self.withdraw(reason=" "), "reason")
        self.refused(self.withdraw(actor="worker:other"), "not assigned")
        self.refused(self.withdraw(actor="subagent:s1"), "may not write")


class ToClosed(Base):
    def to_end(self):
        for files, checks in ((None, None), ({"PLAN.md": "p"}, None), (None, None),
                              ({"review-findings.md": "ok"}, None), (None, {"tests": "pass"}),
                              ({"change.md": "c"}, None)):
            self.go(files, checks)
        self.ok(self.human("approve", "T1", "ship"))

    def close(self):
        return self.cli(["task", "close", "T1", "--reason", "finished"], actor=MANAGER)

    def closed(self):
        self.ok(self.close())
        st = self.state()
        self.assertEqual((st["state"], st["resolution"]), ("closed", "done"))
        for check in (invariants.check_c3, invariants.check_c4, invariants.check_c5):
            self.assertEqual([str(p) for p in check(self.root, self.cfg)], [])

    def test_draft_approve_post_close(self):
        self.to_end()
        self.draft()
        self.mark()
        self.refused(self.close(), "drafts not posted or withdrawn: 1")
        self.ok(self.human("post", "T1", "1"))
        self.mark()
        self.refused(self.close(), "drafts not posted or withdrawn: 1")
        self.ok(self.posted())
        self.closed()

    def test_draft_withdraw_close(self):
        self.to_end()
        self.draft()
        self.mark()
        self.refused(self.close(), "drafts not posted or withdrawn: 1")
        self.ok(self.withdraw())
        self.closed()
        self.mark()
        self.refused(self.withdraw(), "closed")


class Killed(Base):
    """A SIGKILL at each step of the write: the record repairs, and the event is there or not."""

    def run_point(self, point, actor, channel, type_, data):
        proc, mark = spawn(self.tmp, {
            "root": self.root, "cfg": self.cfg, "actor": actor, "channel": channel,
            "op": "append", "task": "T1", "type": type_, "data": data}, fault=point)
        kill_at(self, proc, mark, point)
        ops.append(self.m, "T1", "note.added", {"kind": "note", "text": f"after {point}"})
        for check in (invariants.check_c1, invariants.check_c2, invariants.check_c3,
                      invariants.check_c5, invariants.check_c10):
            self.assertEqual([str(p) for p in check(self.root, self.cfg)], [])
        wrote = point in ("appended", "rendered", "committing")
        n = data["n"]
        self.assertEqual(self.states()[n], type_.split(".")[1] if wrote else "approved")

    def test_every_point(self):
        for point in ("locked", "torn", "appended", "rendered", "committing"):
            for type_, actor, channel in (("outbox.posted", h.HUMAN, "tty"),
                                          ("outbox.withdrawn", h.WORKER, "agent")):
                with self.subTest(point=point, type=type_):
                    d = self.approved()
                    extra = {"sha256": d["sha256"], "ref": "x"} if type_ == "outbox.posted" \
                        else {"reason": "x"}
                    self.run_point(point, actor, channel, type_, dict(extra, n=d["n"]))


class RoundWithRepos(Base):
    """T18 finding 7: `task round` takes the new repos list (spec §4.4)."""

    def setUp(self):
        super().setUp()
        ToClosed.to_end(self)
        ops.task_ship(self.m, "T1")

    def round(self, *repo):
        return self.cli(["task", "round", "T1", "--reason", "feedback", "--source", "review",
                         *repo], actor=MANAGER)

    def test_new_branch(self):
        new = dict(self.repos[0], branch="follow-up")
        self.ok(self.round("--repo", ",".join(f"{k}={v}" for k, v in new.items())))
        self.assertEqual(self.state()["repos"], [new])
        self.assertEqual(self.events()[-1]["data"]["repos"], [new])

    def test_without_repos_the_list_stays(self):
        self.ok(self.round())
        self.assertNotIn("repos", self.events()[-1]["data"])
        self.assertEqual(self.state()["repos"], self.repos)

    def test_an_incomplete_repo_is_refused(self):
        self.mark()
        self.refused(self.round("--repo", "id=home,branch=b"), "missing path")


if __name__ == "__main__":
    unittest.main()
