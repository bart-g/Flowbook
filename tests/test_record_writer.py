"""AC2 write protocol: repair, atomic append, render, commit, lock, config paths, copy-in, scan."""

import copy
import fcntl
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events, ops, records  # noqa: E402
from flowbook.machine import Refused  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.m = h.ctx(self.root, self.cfg, h.MANAGER)
        self.w = h.ctx(self.root, self.cfg, h.WORKER)
        self.rec = os.path.join(self.root, ".flowbook/records")
        self.ev = os.path.join(self.rec, "tasks/T1/events.jsonl")

    def tearDown(self):
        self.p.__exit__(None, None, None)

    def new(self):
        h.new_task(self.m, "T1", self.repos)

    def note(self, text="n"):
        return ops.append(self.m, "T1", "note.added", {"kind": "note", "text": text})

    def commits(self):
        return int(h.git(self.rec, "rev-list", "--count", "HEAD").stdout.strip())


class Paths(unittest.TestCase):
    def test_defaults_and_overrides(self):
        r = records.settings({"version": 1, "flows": {}}, "/p")
        self.assertEqual((r.path, r.staging, r.remote, r.lock_timeout_s),
                         ("/p/.flowbook/records", ".flowbook/staging", None, 10))
        r = records.settings({"version": 1, "flows": {}, "records": {
            "path": "/abs/rec", "staging": "stg", "remote": "origin-url",
            "lock_timeout_s": 3}}, "/p")
        self.assertEqual((r.path, r.staging, r.remote, r.lock_timeout_s),
                         ("/abs/rec", "stg", "origin-url", 3))


class Writer(Base):
    def test_lines_are_canonical_and_chain_verifies(self):
        self.new()
        self.note()
        with open(self.ev, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.endswith(b"\n"))
        evs = [json.loads(x) for x in raw.splitlines()]
        for line, ev in zip(raw.splitlines(keepends=True), evs):
            self.assertEqual(events.line(ev), line)
        self.assertIsNone(events.verify_chain(evs))

    def test_commit_per_change_and_gitignore(self):
        self.new()
        n = self.commits()
        self.note()
        self.assertEqual(self.commits(), n + 1)
        with open(os.path.join(self.rec, ".gitignore")) as f:
            ignored = f.read().split()
        for item in (".lock", "*.flowbook-tmp", "usage/"):
            self.assertIn(item, ignored)
        self.assertEqual(h.git(self.rec, "status", "--porcelain").stdout, "")

    def test_render_task_md(self):
        self.new()
        with open(os.path.join(self.rec, "tasks/T1/task.md")) as f:
            text = f.read()
        self.assertTrue(text.startswith("<!-- rendered by flowbook from events.jsonl; do not edit -->"))
        self.assertIn("| State | ready |", text)
        self.assertIn("## Goal", text)

    def test_torn_tail_repaired(self):
        self.new()
        with open(self.ev, "ab") as f:
            f.write(b'{"v":1,"seq":3,"half')
        self.note()
        evs = h.read_events(self.root, "T1")
        self.assertEqual([e["type"] for e in evs][-2:], ["record.repaired", "note.added"])
        self.assertGreater(evs[-2]["data"]["truncated_bytes"], 0)
        self.assertIsNone(events.verify_chain(evs))

    def test_incomplete_batch_dropped_whole(self):
        self.new()
        with open(self.ev, "rb") as f:
            good = f.read()
        evs = h.read_events(self.root, "T1")
        prev = evs[-1]["hash"]
        part = {"v": 1, "seq": 3, "ts": "2026-12-07T10:00:00Z", "task": "T1",
                "type": "note.added", "actor": h.MANAGER, "channel": "agent",
                "data": {"kind": "note", "text": "a"}, "batch": {"first": 3, "n": 2}}
        sealed = events.seal(part, prev)
        with open(self.ev, "wb") as f:
            f.write(good + events.line(sealed))
        self.note("after")
        evs = h.read_events(self.root, "T1")
        self.assertEqual([e["type"] for e in evs][2:], ["record.repaired", "note.added"])
        self.assertEqual(evs[3]["data"]["text"], "after")

    def test_broken_chain_is_not_repaired(self):
        self.new()
        self.note()
        with open(self.ev, "rb") as f:
            lines = f.read().splitlines(keepends=True)
        ev = json.loads(lines[1])
        ev["data"]["session"] = "fresh"
        lines[1] = events.line(ev)
        with open(self.ev, "wb") as f:
            f.write(b"".join(lines))
        with self.assertRaises(records.RecordError) as cm:
            self.note()
        self.assertIn("seq 2", str(cm.exception))

    def test_unknown_type_on_disk_is_error(self):
        self.new()
        evs = h.read_events(self.root, "T1")
        bad = {"v": 1, "seq": 3, "ts": "2026-12-07T10:00:00Z", "task": "T1",
               "type": "future.thing", "actor": h.MANAGER, "channel": "agent", "data": {}}
        with open(self.ev, "ab") as f:
            f.write(events.line(events.seal(bad, evs[-1]["hash"])))
        with self.assertRaises(records.RecordError):
            self.note()

    def test_unknown_data_keys_kept(self):
        self.new()
        ops.append(self.m, "T1", "note.added", {"kind": "note", "text": "x", "future": 1})
        self.assertEqual(h.read_events(self.root, "T1")[-1]["data"]["future"], 1)

    def test_lock_timeout_writes_nothing(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["records"]["lock_timeout_s"] = 0.3
        c = h.ctx(self.root, cfg, h.MANAGER)
        self.new()
        before = h.read_events(self.root, "T1")
        fd = os.open(os.path.join(self.rec, ".lock"), os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with self.assertRaises(records.LockTimeout):
                ops.append(c, "T1", "note.added", {"kind": "note", "text": "x"})
        finally:
            os.close(fd)
        self.assertEqual(h.read_events(self.root, "T1"), before)

    def test_stale_index_lock_and_tmp_cleared(self):
        self.new()
        open(os.path.join(self.rec, ".git/index.lock"), "w").close()
        open(os.path.join(self.rec, "tasks/T1/.task.md.flowbook-tmp"), "w").close()
        self.note()
        self.assertFalse(os.path.exists(os.path.join(self.rec, ".git/index.lock")))
        self.assertFalse(os.path.exists(os.path.join(self.rec, "tasks/T1/.task.md.flowbook-tmp")))
        self.assertEqual(h.git(self.rec, "status", "--porcelain").stdout, "")

    def test_commit_failure_keeps_event_next_write_commits(self):
        self.new()
        hook = os.path.join(self.rec, ".git/hooks/pre-commit")
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(hook, 0o755)
        self.note("kept")
        self.assertEqual(h.read_events(self.root, "T1")[-1]["data"]["text"], "kept")
        os.remove(hook)
        self.note("next")
        self.assertEqual(h.git(self.rec, "status", "--porcelain").stdout, "")

    def test_data_rule_refuses_and_leaves_no_trace(self):
        self.new()
        n = len(h.read_events(self.root, "T1"))
        with self.assertRaises(Refused):
            ops.append(self.m, "T1", "note.added",
                       {"kind": "note", "text": "password=hunter2hunter2hunter2"})
        cfg = copy.deepcopy(self.cfg)
        cfg["data_rules"] = [{"name": "ticket", "pattern": r"PAT-\d+"}]
        with self.assertRaises(Refused):
            ops.append(h.ctx(self.root, cfg, h.MANAGER), "T1", "note.added",
                       {"kind": "note", "text": "see PAT-123"})
        self.assertEqual(len(h.read_events(self.root, "T1")), n)


class CopyIn(Base):
    def test_stage_done_copies_staging_and_hashes(self):
        self.new()
        h.run_stage(self.root, self.cfg, "T1", self.w, {"extra.txt": "x"})
        ops.stage_start(self.w, "T1")
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1, {"PLAN.md": "the plan"})
        evs = ops.stage_done(self.w, "T1")
        types = [e["type"] for e in evs]
        self.assertEqual(types[-2:], ["stage.done", "gate.requested"])
        dest = os.path.join(self.rec, "tasks/T1/evidence/plan-1/PLAN.md")
        with open(dest) as f:
            self.assertEqual(f.read(), "the plan")
        done = evs[types.index("stage.done")]
        self.assertIn({"path": "PLAN.md", "sha256": h.sha256_text("the plan")},
                      done["data"]["outputs"])
        added = [e for e in evs if e["type"] == "evidence.added"]
        self.assertTrue(any(e["data"]["path"] == "evidence/plan-1/PLAN.md" for e in added))
        self.assertTrue(os.path.exists(
            os.path.join(self.rec, "tasks/T1/evidence/understand-1/extra.txt")))

    def test_task_level_output_goes_to_task_root(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["flows"]["task"]["stages"][0]["outputs"] = [
            {"path": "context.md", "at": "task", "required": True}]
        m, w = h.ctx(self.root, cfg, h.MANAGER), h.ctx(self.root, cfg, h.WORKER)
        h.new_task(m, "T1", self.repos)
        h.run_stage(self.root, cfg, "T1", w, {"context.md": "ctx"})
        with open(os.path.join(self.rec, "tasks/T1/context.md")) as f:
            self.assertEqual(f.read(), "ctx")

    def test_staging_file_with_secret_refused(self):
        self.new()
        ops.stage_start(self.w, "T1")
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1,
                            {"notes.md": "-----BEGIN RSA PRIVATE KEY-----\nabc\n"})
        n = len(h.read_events(self.root, "T1"))
        with self.assertRaises(Refused):
            ops.stage_done(self.w, "T1")
        self.assertEqual(len(h.read_events(self.root, "T1")), n)


if __name__ == "__main__":
    unittest.main()
