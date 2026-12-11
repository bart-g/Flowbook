"""T10: board.md rendered from records alone (spec §9.2, §9.3, §2.3 step 7)."""

import copy
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import record_helpers as h  # noqa: E402
from flowbook import board, machine as M, ops  # noqa: E402

HEADER_ROW = ("| ID | Title | Flow | State | Stage | Level | Pending gate | Worker | Round | "
              "Last event time |")


def clocked(root, cfg, actor, ts, channel="agent"):
    return ops.Context(root=root, config=cfg, actor=actor, channel=channel, clock=lambda: ts)


class Base(unittest.TestCase):
    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.addCleanup(self.p.__exit__, None, None, None)
        self.root, self.cfg, self.repos = self.p.root, self.p.cfg, self.p.repos
        self.mgr = clocked(self.root, self.cfg, h.MANAGER, "2026-12-01T10:00:00Z")
        self.rec = self.mgr.records

    def human(self, ts):
        return clocked(self.root, self.cfg, h.HUMAN, ts, channel="tty")

    def board_path(self):
        return os.path.join(self.rec.path, "board.md")

    def board_bytes(self):
        with open(self.board_path(), "rb") as f:
            return f.read()

    def events_bytes(self, task):
        with open(self.rec.events_path(task), "rb") as f:
            return f.read()

    def section(self, text, title):
        """The lines of one board section, without its heading."""
        lines = text.splitlines()
        start = lines.index(f"## {title}") + 1
        end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")),
                   len(lines))
        return [x for x in lines[start:end] if x]

    def ids_in(self, text, title):
        return [row.split("|")[1].strip() for row in self.section(text, title)
                if row.startswith("| ") and not row.startswith("| ID ")]

    def mixed_records(self):
        """T1 ready, T2 open question, T3 cancelled, T4 superseded, T5 at a gate."""
        h.new_task(self.mgr, "T1", self.repos, title="Ready task")
        h.new_task(self.mgr, "T2", self.repos, title="Asks a question")
        ops.append(h.ctx(self.root, self.cfg, h.WORKER), "T2", "question.asked",
                   {"n": 1, "text": "Which port?"})
        h.new_task(self.mgr, "T3", self.repos, title="Cancelled")
        ops.append(self.human("2026-12-02T09:00:00Z"), "T3", "task.cancelled", {"reason": "no"})
        h.new_task(self.mgr, "T4", self.repos, title="Superseded")
        ops.task_close(self.human("2026-12-03T09:00:00Z"), "T4", reason="dup",
                       resolution="superseded", superseded_by="T1")
        h.new_task(self.mgr, "T5", self.repos, title="At the plan gate")
        w = h.ctx(self.root, self.cfg, h.WORKER)
        h.run_stage(self.root, self.cfg, "T5", w)
        h.run_stage(self.root, self.cfg, "T5", w, files={"PLAN.md": "the plan\n"})


class WriteProtocol(Base):
    def test_every_write_renders_the_board(self):
        h.new_task(self.mgr, "T1", self.repos)
        self.assertTrue(os.path.exists(self.board_path()))
        self.assertEqual(board.render_records(self.rec).encode("utf-8"), self.board_bytes())

    def test_board_is_committed_with_the_event(self):
        h.new_task(self.mgr, "T1", self.repos)
        status = subprocess.run(["git", "-C", self.rec.path, "status", "--porcelain"],
                                capture_output=True, text=True).stdout
        self.assertEqual("", status)


class Regenerates(Base):
    """AC1: Board regenerates identically from records alone."""

    def test_delete_then_render_gives_the_same_bytes(self):
        self.mixed_records()
        before = self.board_bytes()
        os.remove(self.board_path())
        board.write(self.rec)
        self.assertEqual(before, self.board_bytes())

    def test_render_twice_is_identical(self):
        self.mixed_records()
        self.assertEqual(board.render_records(self.rec), board.render_records(self.rec))

    def test_render_does_not_depend_on_a_fresh_records_object(self):
        self.mixed_records()
        fresh = ops.Context(root=self.root, config=self.cfg, actor=h.MANAGER).records
        self.assertEqual(board.render_records(self.rec), board.render_records(fresh))


class Sections(Base):
    def test_four_sections_in_order_with_fixed_columns(self):
        h.new_task(self.mgr, "T1", self.repos)
        text = board.render_records(self.rec)
        self.assertEqual(board.HEADER, text.splitlines()[0])
        heads = [x for x in text.splitlines() if x.startswith("## ")]
        self.assertEqual(["## Waiting on you", "## Active", "## Shipped", "## Closed"], heads)
        self.assertIn(HEADER_ROW, self.section(text, "Active"))

    def test_placement(self):
        self.mixed_records()
        text = board.render_records(self.rec)
        self.assertEqual(["T2", "T5"], self.ids_in(text, "Waiting on you"))
        self.assertEqual(["T1"], self.ids_in(text, "Active"))
        self.assertEqual([], self.ids_in(text, "Shipped"))
        # AC2: closed tasks stay listed; newest closing event first.
        self.assertEqual(["T4", "T3"], self.ids_in(text, "Closed"))

    def test_row_cells(self):
        self.mixed_records()
        text = board.render_records(self.rec)
        t5 = [r for r in self.section(text, "Waiting on you") if r.startswith("| T5 ")][0]
        cells = [c.strip() for c in t5.strip("|").split("|")]
        self.assertEqual(["T5", "At the plan gate", "task", "gate"], cells[:4])
        self.assertEqual(["L2", "plan", "fb-w1", "1"], cells[5:9])
        t3 = [r for r in self.section(text, "Closed") if r.startswith("| T3 ")][0]
        cells = [c.strip() for c in t3.strip("|").split("|")]
        self.assertEqual("closed (cancelled)", cells[3])
        self.assertEqual("2026-12-02T09:00:00Z", cells[9])

    def test_question_answered_leaves_waiting(self):
        h.new_task(self.mgr, "T1", self.repos)
        ops.append(h.ctx(self.root, self.cfg, h.WORKER), "T1", "question.asked",
                   {"n": 1, "text": "q"})
        self.assertEqual(["T1"], self.ids_in(board.render_records(self.rec), "Waiting on you"))
        ops.append(self.human("2026-12-02T00:00:00Z"), "T1", "question.answered",
                   {"n": 1, "answer": "a"})
        text = self.board_bytes().decode("utf-8")
        self.assertEqual([], self.ids_in(text, "Waiting on you"))
        self.assertEqual(["T1"], self.ids_in(text, "Active"))

    def test_outbox_draft_and_cancel_request_wait_on_the_human(self):
        h.new_task(self.mgr, "T1", self.repos)
        h.new_task(self.mgr, "T2", self.repos)
        try:
            from flowbook import outbox
        except ImportError:
            outbox = None
        if outbox is not None:
            staging = os.path.join(self.root, self.cfg["records"]["staging"], "T1")
            os.makedirs(staging, exist_ok=True)
            with open(os.path.join(staging, "draft.md"), "w") as f:
                f.write("a draft\n")
            outbox.add(self.mgr, "T1", "draft.md", "change request")
        else:  # fallback goes away once T09 (flowbook.outbox) is on main
            ops.append(self.mgr, "T1", "outbox.drafted",
                       {"n": 1, "sha256": "a" * 64, "target": "change request"})
        ops.cancel_request(self.mgr, "T2", reason="not needed")
        self.assertEqual(["T1", "T2"],
                         self.ids_in(board.render_records(self.rec), "Waiting on you"))

    def test_title_pipe_is_escaped(self):
        h.new_task(self.mgr, "T1", self.repos, title="a | b")
        self.assertIn("| T1 | a \\| b |", board.render_records(self.rec))

    def test_empty_records(self):
        text = board.render_records(self.rec)
        self.assertEqual(4, text.count("\n-\n"))


class Pure(unittest.TestCase):
    """render() is a pure function of folded states and pinned snapshots."""

    def state(self, task, **kw):
        st = M.initial(task)
        st.update(exists=True, title=task, flow="task", state="ready", round=1,
                  last={"seq": 1, "hash": "0" * 64, "ts": "2026-12-01T00:00:00Z"})
        st.update(kw)
        return st

    def test_shipped_section_and_sort_by_id(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        entries = [board.Entry(t, self.state(t, state="shipped"), cfg, False)
                   for t in ("T9", "T10", "A1")]
        text = board.render(entries)
        lines = [x for x in text.splitlines() if x.startswith("| ") and "| ID |" not in x]
        self.assertEqual(["A1", "T10", "T9"], [x.split("|")[1].strip() for x in lines])
        self.assertIn("## Shipped", text)

    def test_closed_ties_sort_by_id(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        ts = "2026-12-05T00:00:00Z"
        entries = [board.Entry(t, self.state(t, state="closed", resolution="done", closed_ts=ts),
                               cfg, False) for t in ("T2", "T1")]
        text = board.render(entries)
        self.assertLess(text.index("| T1 "), text.index("| T2 "))

    def test_no_levels_mode_reads_none(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        text = board.render([board.Entry("T1", self.state("T1", level=None), cfg, False)])
        row = [x for x in text.splitlines() if x.startswith("| T1 ")][0]
        self.assertEqual("none", row.split("|")[6].strip())

    def test_input_order_does_not_matter(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        a = [board.Entry(t, self.state(t), cfg, False) for t in ("T1", "T2", "T3")]
        self.assertEqual(board.render(a), board.render(list(reversed(a))))


class CancelOpen(unittest.TestCase):
    def ev(self, t):
        return {"type": t}

    def test_request_is_open_until_a_reopen(self):
        self.assertFalse(board.cancel_open([self.ev("task.created")]))
        self.assertTrue(board.cancel_open([self.ev("task.created"), self.ev("cancel.requested")]))
        self.assertFalse(board.cancel_open([self.ev("cancel.requested"),
                                            self.ev("task.reopened")]))
        self.assertTrue(board.cancel_open([self.ev("task.reopened"),
                                           self.ev("cancel.requested")]))


class NoEvents(Base):
    """AC6: rendering never changes task state and writes no event."""

    def test_render_writes_no_event_and_no_commit(self):
        self.mixed_records()
        before = {t: self.events_bytes(t) for t in ("T1", "T2", "T3", "T4", "T5")}
        head = subprocess.run(["git", "-C", self.rec.path, "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout
        board.write(self.rec)
        board.render_records(self.rec)
        self.assertEqual(before, {t: self.events_bytes(t) for t in before})
        self.assertEqual(head, subprocess.run(["git", "-C", self.rec.path, "rev-parse", "HEAD"],
                                              capture_output=True, text=True).stdout)


class Unreadable(Base):
    def test_a_broken_record_does_not_stop_other_writes(self):
        h.new_task(self.mgr, "T1", self.repos)
        p = self.rec.events_path("T1")
        with open(p, "rb") as f:
            raw = f.read()
        with open(p, "wb") as f:
            f.write(raw.replace(b'"Example"', b'"Edited!"', 1))
        h.new_task(self.mgr, "T2", self.repos)
        text = self.board_bytes().decode("utf-8")
        row = [x for x in self.section(text, "Active") if x.startswith("| T1 ")][0]
        self.assertIn("| unreadable |", row)
        self.assertEqual(["T1", "T2"], self.ids_in(text, "Active"))


if __name__ == "__main__":
    unittest.main()
