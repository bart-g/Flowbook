"""Tests for the independent review of T06 (EV/independent-review.md): B1, B2, S1 to S5, M1 to M9."""

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events, machine, ops, records  # noqa: E402
from flowbook.machine import Refused  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


class Base(unittest.TestCase):
    config = None

    def setUp(self):
        self.p = h.TempProject(self.config)
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.hu = h.ctx(self.root, self.cfg, h.HUMAN, channel="tty")
        self.rec = os.path.join(self.root, ".flowbook/records")
        self.ev = os.path.join(self.rec, "tasks/T1/events.jsonl")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def to_plan_gate(self):
        h.new_task(self.m, "T1", self.repos)
        h.run_stage(self.root, self.cfg, "T1", self.w)
        h.run_stage(self.root, self.cfg, "T1", self.w, {"PLAN.md": "plan"})

    def raw(self):
        with open(self.ev, "rb") as f:
            return f.read()

    def head(self):
        return h.git(self.rec, "rev-parse", "HEAD").stdout.strip()

    def assert_untouched(self, fn, before_raw):
        head = self.head()
        with self.assertRaises(records.RecordError):
            fn()
        self.assertEqual(self.raw(), before_raw, "nothing may be written")
        self.assertEqual(self.head(), head, "nothing may be committed")


class B1MiddleDamage(Base):
    def damaged(self, mutate):
        self.to_plan_gate()
        lines = self.raw().split(b"\n")
        mutate(lines)
        bad = b"\n".join(lines)
        with open(self.ev, "wb") as f:
            f.write(bad)
        return bad

    def test_cut_bytes_in_middle_line_is_an_error(self):
        bad = self.damaged(lambda ls: ls.__setitem__(2, ls[2][:20] + ls[2][25:]))
        with self.assertRaises(records.RecordError) as cm:
            ops.load(self.m, "T1")
        self.assertIn("seq 3", str(cm.exception))
        self.assert_untouched(lambda: ops.append(self.m, "T1", "note.added",
                                                 {"kind": "note", "text": "x"}), bad)

    def test_carriage_return_is_not_a_line_end(self):
        bad = self.damaged(lambda ls: ls.__setitem__(0, ls[0][:30] + b"\r" + ls[0][30:]))
        with self.assertRaises(records.RecordError):
            ops.load(self.m, "T1")
        self.assert_untouched(lambda: h.new_task(self.m, "T1", self.repos), bad)

    def test_complete_last_line_that_does_not_parse_is_repaired(self):
        h.new_task(self.m, "T1", self.repos)
        with open(self.ev, "ab") as f:
            f.write(b'{"v":1,"seq":3,"broken\n')
        ops.append(self.m, "T1", "note.added", {"kind": "note", "text": "x"})
        self.assertEqual([e["type"] for e in h.read_events(self.root, "T1")][2:],
                         ["record.repaired", "note.added"])


class B2StaleYesTwice(Base):
    def test_second_yes_lets_the_stage_start(self):
        self.to_plan_gate()
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})
        h.edit(self.root, "# edit after yes")
        with self.assertRaises(Refused):
            ops.stage_start(self.w, "T1")
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "plan", "answer": "yes", "comment": "", "stamp": {}})
        ev = ops.stage_start(self.w, "T1")
        self.assertEqual(ev["data"]["stage"], "execute")


class S1CommittedPrefix(Base):
    def test_deleted_tail_is_refused_and_not_committed(self):
        self.to_plan_gate()
        evs = h.read_events(self.root, "T1")
        b = evs[-1]["batch"]
        keep = b"".join(events.line(e) for e in evs[:b["first"] - 1])
        with open(self.ev, "wb") as f:
            f.write(keep)
        self.assert_untouched(lambda: ops.append(self.m, "T1", "note.added",
                                                 {"kind": "note", "text": "x"}), keep)
        problems = records.Records(records.settings(self.cfg, self.root)).history_check("T1")
        self.assertTrue(problems)

    def test_history_check_clean_record(self):
        self.to_plan_gate()
        rec = records.Records(records.settings(self.cfg, self.root))
        self.assertEqual(rec.history_check("T1"), [])

    def test_history_check_sees_a_rewrite_committed_by_hand(self):
        self.to_plan_gate()
        evs = h.read_events(self.root, "T1")
        with open(self.ev, "wb") as f:
            f.write(b"".join(events.line(e) for e in evs[:3]))
        h.git(self.rec, "commit", "-q", "-am", "hand rewrite")
        rec = records.Records(records.settings(self.cfg, self.root))
        self.assertTrue(rec.history_check("T1"))


class S2NoTestHooksFromEnv(Base):
    def test_shipped_code_reads_no_test_variable(self):
        for dirpath, _, files in os.walk(os.path.join(ROOT, "flowbook")):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(dirpath, name)) as f:
                        self.assertNotIn("FLOWBOOK_TEST", f.read(), name)

    def test_env_variable_does_not_freeze_a_writer(self):
        h.new_task(self.m, "T1", self.repos)
        spec = os.path.join(os.path.dirname(self.root), "s2.json")
        with open(spec, "w") as f:
            json.dump({"root": self.root, "cfg": self.cfg, "actor": h.MANAGER, "op": "notes",
                       "task": "T1", "count": 1, "tag": "s2"}, f)
        env = dict(os.environ, **h.GIT_ENV, FLOWBOOK_TEST_FAULT="locked",
                   FLOWBOOK_TEST_FAULT_MARK=spec + ".mark")
        proc = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "record_child.py"),
                               spec], env=env, timeout=60, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())


class S3OneRead(Base):
    def test_copy_is_the_bytes_that_were_hashed_and_scanned(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        d = h.write_stage_files(self.root, self.cfg, "T1", "understand", 1, {"a.md": "first"})
        real = records.scan

        def swap(cfg, items):
            with open(os.path.join(d, "a.md"), "w") as f:
                f.write("password=swappedafterthehash")
            return real(cfg, items)
        with mock.patch.object(records, "scan", swap):
            evs = ops.stage_done(self.w, "T1")
        added = [e for e in evs if e["type"] == "evidence.added"
                 and e["data"]["path"].endswith("a.md")][0]
        with open(os.path.join(self.rec, "tasks/T1", added["data"]["path"])) as f:
            text = f.read()
        self.assertEqual(text, "first")
        self.assertEqual(added["data"]["sha256"], h.sha256_text("first"))


class S4EvidenceHashedByCli(Base):
    def test_append_refuses_evidence(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        with self.assertRaises(Refused):
            ops.append(self.w, "T1", "evidence.added", {
                "stage": "understand", "attempt": 1, "path": "x", "sha256": "0" * 64,
                "bytes": 1, "kind": "check", "check": "tests", "result": "pass", "stamp": {}})

    def test_record_evidence_hashes_and_copies(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        evs = h.record_check(self.w, "T1", "understand", 1, "tests", "pass")
        d = evs[-1]["data"]
        self.assertEqual(d["path"], "evidence/understand-1/tests.log")
        self.assertEqual(d["sha256"], h.sha256_text("tests: pass\n"))
        self.assertEqual(d["bytes"], len("tests: pass\n"))
        with open(os.path.join(self.rec, "tasks/T1", d["path"])) as f:
            self.assertEqual(f.read(), "tests: pass\n")

    def test_record_evidence_path_must_stay_in_staging(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        for bad in ("../x.log", "/etc/hosts", "missing.log"):
            with self.assertRaises(Refused):
                ops.record_evidence(self.w, "T1", bad, kind="log")


class S5StampFailureIsARefusal(Base):
    def test_missing_worktree(self):
        h.new_task(self.m, "T1", self.repos)
        gone = [dict(self.repos[0], worktree=self.root + "-gone")]
        ops.append(self.m, "T1", "task.repos_changed", {"repos": gone, "reason": "moved"})
        with self.assertRaises(Refused) as cm:
            ops.stage_start(self.w, "T1")
        self.assertIn("stamp", str(cm.exception))


class M1NonCanonical(Base):
    def test_duplicate_keys_line_is_an_error(self):
        h.new_task(self.m, "T1", self.repos)
        ops.append(self.m, "T1", "note.added", {"kind": "note", "text": "x"})
        lines = self.raw().split(b"\n")
        lines[1] = b'{"type":"gate.answered","channel":"tty",' + lines[1][1:]
        bad = b"\n".join(lines)
        with open(self.ev, "wb") as f:
            f.write(bad)
        with self.assertRaises(records.RecordError):
            ops.load(self.m, "T1")
        self.assert_untouched(lambda: ops.append(self.m, "T1", "note.added",
                                                 {"kind": "note", "text": "y"}), bad)


class M3RoundEntry(Base):
    def shipped(self):
        cfg = self.cfg
        h.new_task(self.m, "T1", self.repos, level="L1")
        for files in ({}, {"PLAN.md": "p"}, {}, {"review-findings.md": "r"}):
            h.run_stage(self.root, cfg, "T1", self.w, files)
        h.run_stage(self.root, cfg, "T1", self.w, checks={"tests": "pass"})
        h.run_stage(self.root, cfg, "T1", self.w, {"change.md": "c"})
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "ship", "answer": "yes", "comment": "", "stamp": {}})
        ops.task_ship(self.m, "T1")

    def test_entry_must_be_named_and_not_after_rounds_entry(self):
        self.shipped()
        with self.assertRaises(Refused):
            ops.append(self.m, "T1", "round.started",
                       {"round": 2, "reason": "r", "source": "s"})
        with self.assertRaises(Refused):
            ops.round_start(self.m, "T1", reason="r", source="s", entry="confirm")
        ops.round_start(self.m, "T1", reason="r", source="s", entry="plan")
        self.assertEqual(ops.load(self.m, "T1")["cursor_stage"], "plan")


class M4FullBase(Base):
    def test_short_base_refused(self):
        short = [dict(self.repos[0], base=self.repos[0]["base"][:12])]
        with self.assertRaises(Refused):
            h.new_task(self.m, "T1", short)


class M5RetypeWithPendingGate(Base):
    # Changed by T07 (AC2b, spec §8.5 step 3): the retype batch withdraws the old flow's pending
    # gates first (reason `retyped`), so none survives the retype. A bare `task.retyped` applied
    # while a gate is pending is still refused.
    RETYPE = {"from_flow": "task", "to_flow": "task", "cursor": "execute", "carried": [],
              "reason": "x"}

    def test_retype_withdraws_pending_gates_in_its_batch(self):
        self.to_plan_gate()
        st = ops.load(self.m, "T1")
        evs = ops.append(self.hu, "T1", "task.retyped",
                         dict(self.RETYPE, config_version=st["config_version"]))
        self.assertEqual([e["type"] for e in evs],
                         ["gate.withdrawn", "task.retyped", "gate.requested"])
        self.assertEqual(evs[0]["data"], {"gate": "plan", "reason": "retyped"})
        self.assertEqual(sorted(ops.load(self.m, "T1")["pending"]), ["plan"])   # the new request

    def test_bare_retype_refused_while_gate_pending(self):
        self.to_plan_gate()
        st = ops.load(self.m, "T1")
        ev = {"type": "task.retyped", "actor": dict(h.HUMAN), "channel": "tty",
              "data": dict(self.RETYPE, config_version=st["config_version"])}
        with self.assertRaises(Refused):
            machine.apply(st, ev, self.m.records.load_snapshot, None)


class M6LeaveGateUsesAnsweredGates(unittest.TestCase):
    def test_withdrawn_gate_does_not_move_cursor(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        repo = {"id": "home", "path": "/r", "worktree": "/r", "branch": "b", "target": "main",
                "base": "a" * 40}
        raw = [
            ("task.created", h.MANAGER, {"title": "t", "flow": "task", "goal": "g",
                                         "criteria": [], "output": "o", "repos": [repo],
                                         "config_version": "v", "links": [],
                                         "level": {"proposed": "L3", "chosen": "L3",
                                                   "reason": "r"}}),
            ("gate.requested", events.CLI_ACTOR, {"gate": "plan", "after_stage": "plan",
                                                 "resume_cursor": "execute",
                                                 "resume_state": "ready", "stamp": {}}),
            ("gate.requested", events.CLI_ACTOR, {"gate": "impl", "after_stage": "review",
                                                 "resume_cursor": "test",
                                                 "resume_state": "ready", "stamp": {}}),
            ("gate.withdrawn", events.CLI_ACTOR, {"gate": "impl", "reason": "level_lowered"}),
            ("gate.answered", h.HUMAN, {"gate": "plan", "answer": "yes", "comment": "",
                                        "stamp": {}}),
        ]
        evs, prev = [], events.ZERO_HASH
        for i, (t, actor, data) in enumerate(raw, 1):
            ev = events.seal({"v": 1, "seq": i, "ts": "2026-12-07T10:00:00Z", "task": "T1",
                              "type": t, "actor": actor,
                              "channel": "tty" if actor is h.HUMAN else "agent",
                              "data": data}, prev)
            prev = ev["hash"]
            evs.append(ev)
        st = machine.fold(evs, lambda v: cfg)
        self.assertEqual((st["state"], st["cursor_stage"]), ("ready", "execute"))


class M8CopyInPaths(Base):
    def test_staging_folder_link_refused(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        d = h.staging_dir(self.root, self.cfg, "T1", "understand", 1)
        shutil.rmtree(d, ignore_errors=True)
        elsewhere = os.path.join(os.path.dirname(self.root), "elsewhere")
        os.makedirs(elsewhere)
        with open(os.path.join(elsewhere, "handoff.md"), "w") as f:
            f.write("## Status\ndone\n\n## Done\nx\n\n## Next\ny\n")
        os.symlink(elsewhere, d)
        with self.assertRaises(Refused):
            ops.stage_done(self.w, "T1")

    def test_task_output_cannot_overwrite_the_record(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["flows"]["task"]["stages"][0]["outputs"] = [
            {"path": "task.md", "at": "task", "required": True}]
        m, w = h.ctx(self.root, cfg, h.MANAGER), h.ctx(self.root, cfg, h.WORKER)
        h.new_task(m, "T1", self.repos)
        ops.stage_start(w, "T1")
        h.write_stage_files(self.root, cfg, "T1", "understand", 1, {"task.md": "fake"})
        with self.assertRaises(Refused):
            ops.stage_done(w, "T1")


MISSING_F = copy.deepcopy(h.EXAMPLE_CONFIG)
MISSING_F["flows"]["task"]["close"] = {"requires": ["e2e"]}


class M9MissingFreshSetCheck(Base):
    config = MISSING_F

    def test_ship_refused_when_an_f_check_never_ran(self):
        h.new_task(self.m, "T1", self.repos, level="L1")
        for files in ({}, {"PLAN.md": "p"}, {}, {"review-findings.md": "r"}):
            h.run_stage(self.root, self.cfg, "T1", self.w, files)
        h.run_stage(self.root, self.cfg, "T1", self.w, checks={"tests": "pass"})
        h.run_stage(self.root, self.cfg, "T1", self.w, {"change.md": "c"})
        ops.append(self.hu, "T1", "gate.answered",
                   {"gate": "ship", "answer": "yes", "comment": "", "stamp": {}})
        with self.assertRaises(Refused) as cm:
            ops.task_ship(self.m, "T1")
        self.assertIn("e2e: missing", str(cm.exception))


class N1EvidenceWrittenOnce(Base):
    """Round 2 N1: a check file recorded earlier in the attempt is never overwritten."""

    def start(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        h.record_check(self.w, "T1", "understand", 1, "tests", "pass")
        return h.staging_dir(self.root, self.cfg, "T1", "understand", 1)

    def recorded_matches_disk(self):
        ev = [e for e in h.read_events(self.root, "T1") if e["type"] == "evidence.added"
              and e["data"]["path"] == "evidence/understand-1/tests.log"]
        with open(os.path.join(self.rec, "tasks/T1", ev[0]["data"]["path"]), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), ev[0]["data"]["sha256"])
        return ev

    def test_changed_check_file_refuses_stage_done(self):
        d = self.start()
        with open(os.path.join(d, "tests.log"), "w") as f:
            f.write("tests: changed later\n")
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        n = len(h.read_events(self.root, "T1"))
        with self.assertRaises(Refused) as cm:
            ops.stage_done(self.w, "T1")
        self.assertIn("tests.log", str(cm.exception))
        self.assertEqual(len(h.read_events(self.root, "T1")), n)
        self.recorded_matches_disk()

    def test_unchanged_check_file_is_not_recorded_twice(self):
        self.start()
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        ops.stage_done(self.w, "T1")
        self.assertEqual(len(self.recorded_matches_disk()), 1)

    def test_same_name_cannot_be_recorded_twice(self):
        self.start()
        with self.assertRaises(Refused):
            h.record_check(self.w, "T1", "understand", 1, "tests", "fail")
        self.recorded_matches_disk()


class N2LinkedSubfolder(Base):
    def setup_link(self):
        h.new_task(self.m, "T1", self.repos)
        ops.stage_start(self.w, "T1")
        d = h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        outside = os.path.join(os.path.dirname(self.root), "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "s.txt"), "w") as f:
            f.write("outside")
        os.symlink(outside, os.path.join(d, "lnk"))

    def test_record_evidence_refuses_linked_subfolder(self):
        self.setup_link()
        with self.assertRaises(Refused):
            ops.record_evidence(self.w, "T1", "lnk/s.txt", kind="log")

    def test_stage_done_refuses_linked_subfolder(self):
        self.setup_link()
        with self.assertRaises(Refused):
            ops.stage_done(self.w, "T1")


if __name__ == "__main__":
    unittest.main()
