"""AC1b and AC4: SIGKILL a real writing process at several points; the record stays valid."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events, ops  # noqa: E402

CHILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "record_child.py")


def spawn(tmp, spec, fault=None):
    env = dict(os.environ, **h.GIT_ENV)
    mark = os.path.join(tmp, f"fault-reached-{time.monotonic_ns()}")
    if fault:
        spec = dict(spec, fault=fault, mark=mark)
    path = os.path.join(tmp, f"spec-{time.monotonic_ns()}.json")
    with open(path, "w") as f:
        json.dump(spec, f)
    return subprocess.Popen([sys.executable, CHILD, path], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE), mark


def kill(proc):
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    proc.stdout.close()
    proc.stderr.close()


def batches_complete(evs):
    i = 0
    while i < len(evs):
        b = evs[i].get("batch")
        n = b["n"] if b else 1
        if b:
            assert b["first"] == evs[i]["seq"], "batch must start at its first"
            assert len(evs[i:i + n]) == n, "incomplete batch"
            for e in evs[i:i + n]:
                assert e.get("batch") == b, "batch lines interleaved"
        i += n
    return True


class KillMidWrite(unittest.TestCase):
    POINTS = ["locked", "copying", "torn", "appended", "rendered", "committing"]

    def run_point(self, point):
        with h.TempProject() as p:
            m = h.ctx(p.root, p.cfg, h.MANAGER)
            w = h.ctx(p.root, p.cfg, h.WORKER)
            h.new_task(m, "T1", p.repos)
            h.run_stage(p.root, p.cfg, "T1", w)
            ops.stage_start(w, "T1")
            h.write_stage_files(p.root, p.cfg, "T1", "plan", 1, {"PLAN.md": "plan"})
            before = h.read_events(p.root, "T1")

            proc, mark = spawn(os.path.dirname(p.root), {
                "root": p.root, "cfg": p.cfg, "actor": h.WORKER, "op": "stage_done",
                "task": "T1"}, fault=point)
            deadline = time.time() + 30
            while not os.path.exists(mark):
                if proc.poll() is not None:
                    self.fail(f"child exited before {point}: {proc.stderr.read().decode()}")
                if time.time() > deadline:
                    kill(proc)
                    self.fail(f"fault point {point} never reached")
                time.sleep(0.02)
            kill(proc)
            self.assertEqual(proc.returncode, -signal.SIGKILL)

            # The next write repairs and continues.
            ops.append(m, "T1", "note.added", {"kind": "note", "text": f"after {point}"})
            evs = h.read_events(p.root, "T1")
            self.assertIsNone(events.verify_chain(evs))
            self.assertTrue(batches_complete(evs))
            types = [e["type"] for e in evs]
            st = ops.load(m, "T1")
            if "stage.done" in types[len(before):]:
                self.assertEqual(st["state"], "gate")
                self.assertIn("gate.requested", types[len(before):])
            else:
                self.assertEqual(st["state"], "running")
            if point == "torn":
                self.assertIn("record.repaired", types)
            with open(os.path.join(p.root, ".flowbook/records/tasks/T1/task.md")) as f:
                self.assertIn(f"| State | {st['state']} |", f.read())
            rec = os.path.join(p.root, ".flowbook/records")
            self.assertEqual(h.git(rec, "status", "--porcelain").stdout, "")
            leftovers = [n for _, _, fs in os.walk(rec) for n in fs if n.endswith("flowbook-tmp")]
            self.assertEqual(leftovers, [])
            # The task can go on: the human answers the gate or the worker ends the stage.
            if st["state"] == "running":
                ops.stage_done(w, "T1")
            self.assertEqual(ops.load(m, "T1")["state"], "gate")
            return types[len(before):]

    def test_every_point(self):
        seen = {}
        for point in self.POINTS:
            with self.subTest(point=point):
                seen[point] = self.run_point(point)
        # Before the append nothing changed; a torn batch was dropped whole.
        self.assertNotIn("stage.done", seen["locked"])
        self.assertNotIn("stage.done", seen["torn"])
        self.assertNotIn("stage.done", seen["copying"])
        for point in ("appended", "rendered", "committing"):
            self.assertIn("stage.done", seen[point])


class KillDuringRepair(unittest.TestCase):
    """Review M2: a kill while a torn tail is being repaired leaves a record that still repairs."""

    def test_kill_while_repairing(self):
        with h.TempProject() as p:
            m = h.ctx(p.root, p.cfg, h.MANAGER)
            h.new_task(m, "T1", p.repos)
            ev = os.path.join(p.root, ".flowbook/records/tasks/T1/events.jsonl")
            with open(ev, "ab") as f:
                f.write(b'{"v":1,"seq":3,"half')
            proc, mark = spawn(os.path.dirname(p.root), {
                "root": p.root, "cfg": p.cfg, "actor": h.MANAGER, "op": "notes",
                "task": "T1", "count": 1, "tag": "x"}, fault="repairing")
            deadline = time.time() + 30
            while not os.path.exists(mark):
                self.assertIsNone(proc.poll(), proc.stderr.read().decode() if proc.poll() else "")
                self.assertLess(time.time(), deadline)
                time.sleep(0.02)
            kill(proc)
            ops.append(m, "T1", "note.added", {"kind": "note", "text": "after"})
            evs = h.read_events(p.root, "T1")
            self.assertIsNone(events.verify_chain(evs))
            self.assertEqual([e["type"] for e in evs][2:], ["record.repaired", "note.added"])


if __name__ == "__main__":
    unittest.main()
