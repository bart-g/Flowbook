"""AC5: processes writing at once never corrupt or interleave the log."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import events, ops  # noqa: E402
from test_record_kill import batches_complete, spawn  # noqa: E402


class TwoWriters(unittest.TestCase):
    def test_parallel_writers(self):
        writers, per = 4, 12
        with h.TempProject() as p:
            m = h.ctx(p.root, p.cfg, h.MANAGER)
            h.new_task(m, "T1", p.repos)
            tmp = os.path.dirname(p.root)
            procs = [spawn(tmp, {"root": p.root, "cfg": p.cfg, "actor": h.WORKER,
                                 "op": "stages", "task": "T1"})[0]]
            procs += [spawn(tmp, {"root": p.root, "cfg": p.cfg, "actor": h.MANAGER,
                                 "op": "notes", "task": "T1", "count": per,
                                 "tag": f"w{k}"})[0] for k in range(writers)]
            for proc in procs:
                _, err = proc.communicate(timeout=180)
                self.assertEqual(proc.returncode, 0, err.decode())
            evs = h.read_events(p.root, "T1")
            self.assertIsNone(events.verify_chain(evs))
            self.assertTrue(batches_complete(evs))
            notes = [e["data"]["text"] for e in evs if e["type"] == "note.added"]
            self.assertEqual(len(notes), writers * per)
            for k in range(writers):
                mine = [n for n in notes if n.startswith(f"w{k}-")]
                self.assertEqual(mine, [f"w{k}-{i}" for i in range(per)])
            self.assertEqual([e["seq"] for e in evs], list(range(1, len(evs) + 1)))
            rec = os.path.join(p.root, ".flowbook/records")
            self.assertEqual(h.git(rec, "status", "--porcelain").stdout, "")
            self.assertEqual(ops.load(m, "T1")["state"], "gate")
            done = [e for e in evs if e["type"] == "stage.done" and e["data"]["stage"] == "plan"]
            self.assertEqual(len(done), 1)
            b = done[0]["batch"]
            self.assertEqual([e["batch"] for e in evs[b["first"] - 1:b["first"] - 1 + b["n"]]],
                             [b] * b["n"])
            self.assertGreaterEqual(b["n"], 3)


if __name__ == "__main__":
    unittest.main()
