"""Decision M1-14: the live config drops `levels` while a task has a level. A human may migrate
the task (the level is removed; the preview and the notify message say so before the human
confirms). Until then the task keeps its level and every refusal says why and what to do. The
other M1-10 refusals stay; a retype from a task with no level into a config with levels works."""

import copy
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import invariants, ops  # noqa: E402
from flowbook import machine as M  # noqa: E402


def types(evs):
    return [e["type"] for e in evs]


class Dropped(hh.Base):
    NOTIFY = True

    def drop_levels(self):
        self.cfg.pop("levels", None)
        for f in self.cfg["flows"].values():
            f.pop("levels", None)

    def at_review_done(self):
        """L2: plan gate answered, execute and review done; no impl gate at L2."""
        self.to_plan_gate()
        code, _, err = self.human("approve", "T1")
        self.assertEqual(code, 0, err)
        self.go()                                   # execute
        self.go({"review-findings.md": "ok"})      # review

    def test_tty_migrate_removes_the_level_and_the_preview_says_so(self):
        self.at_review_done()
        self.drop_levels()
        code, _, err = self.human("migrate", "T1", "--reason", "levels gone")
        self.assertEqual(code, 0, err)
        shown = self.term.text()
        self.assertIn("removes level L2", shown)
        self.assertIn("gates that stop applying: none", shown)
        self.assertIn("gates that start applying: impl", shown)
        self.assertIsNone(self.state()["level"])
        evs = self.events()
        mine = [e for e in evs if not e["type"].startswith("approval.")]   # gate codes (notify)
        self.assertEqual(types(mine[-2:]), ["task.config_migrated", "gate.requested"])
        self.assertEqual(mine[-1]["data"]["gate"], "impl")
        folded = M.fold(evs, self.m.records.load_snapshot)
        self.assertIsNone(folded["level"])
        self.assertEqual(invariants.check_c4(self.root, self.cfg), [])

    def test_code_notify_names_the_level_before_the_human_confirms(self):
        self.drop_levels()
        code, _, err = self.request("migrate", "T1", "--reason", "levels gone")
        self.assertEqual(code, 0, err)
        msg = self.notified()[-1]
        self.assertIn("removes level L2", msg)
        self.assertEqual(self.state()["level"], "L2")       # nothing changed yet
        code, _, err = self.human("migrate", "T1", "--reason", "levels gone",
                                  code=self.codes()[-1], actor="manager:mgr")
        self.assertEqual(code, 0, err)
        self.assertIsNone(self.state()["level"])
        self.assertEqual(invariants.check_c4(self.root, self.cfg), [])

    def test_an_agent_or_plain_record_cannot_migrate(self):
        self.drop_levels()
        code, _, err = self.human("migrate", "T1", "--reason", "x", env={"FLOWBOOK_AGENT": "1"})
        self.assertEqual(code, 2, err)
        st = self.state()
        with self.assertRaises(M.Refused):
            ops.append(self.m, "T1", "task.config_migrated",
                       {"from": st["config_version"], "to": self.m.version, "reason": "x"})
        self.assertEqual(self.state()["level"], "L2")

    def test_without_migrate_the_task_keeps_its_level_and_each_refusal_says_why(self):
        started = ops.stage_start(self.w, "T1")
        h.write_stage_files(self.root, self.cfg, "T1", started["data"]["stage"],
                            started["data"]["attempt"], None, "done")
        self.drop_levels()
        w = h.ctx(self.root, self.cfg, h.WORKER)
        with self.assertRaises(M.Refused) as done:
            ops.stage_done(w, "T1")
        for text in ("keeps level L2", "no levels", "human migrate T1", "removed",
                     "cancel", "supersede"):
            self.assertIn(text, str(done.exception))
        self.assertEqual(self.state()["level"], "L2")

    def test_stage_start_refusal_says_why(self):
        self.drop_levels()
        with self.assertRaises(M.Refused) as start:
            ops.stage_start(h.ctx(self.root, self.cfg, h.WORKER), "T1")
        self.assertIn("keeps level L2", str(start.exception))
        self.assertIn("human migrate T1", str(start.exception))

    def test_retype_into_a_no_levels_config_is_refused_with_the_choice(self):
        self.drop_levels()
        for extra in ([], ["--level", "L1"]):
            with self.subTest(extra=extra):
                code, _, err = self.human("retype", "T1", "task", *extra, "--reason", "x")
                self.assertEqual(code, 2, err)
                for text in ("keeps level L2", "human migrate T1", "removed", "cancel"):
                    self.assertIn(text, err)
        self.assertEqual(self.state()["level"], "L2")


class OtherRefusalsStay(hh.Base):
    def test_level_missing_from_a_config_that_still_has_levels(self):
        del self.cfg["levels"]["L2"]
        self.cfg["levels"]["default"] = "L1"
        code, _, err = self.human("migrate", "T1", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertIn("retype with a level", err)
        self.assertEqual(self.state()["level"], "L2")


class NoLevelTask(hh.Base):
    LEVEL = False

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg.pop("levels", None)
        for f in cfg["flows"].values():
            f.pop("levels", None)
        return cfg

    def setUp(self):
        super().setUp()
        h.new_task(self.m, "T1", self.repos, level=None, flow="task")

    def test_migrate_into_a_config_that_adds_levels_is_refused_with_a_true_hint(self):
        self.cfg["levels"] = copy.deepcopy(h.EXAMPLE_CONFIG["levels"])
        code, _, err = self.human("migrate", "T1", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertIn("retype with --level", err)

    def test_retype_with_a_level_into_a_config_that_adds_levels_works(self):
        """The hint above must be true: before the fix this crashed (names.index(None))."""
        self.cfg["levels"] = copy.deepcopy(h.EXAMPLE_CONFIG["levels"])
        code, _, err = self.human("retype", "T1", "task", "--level", "L2", "--reason", "levels")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["level"], "L2")
        self.assertEqual(invariants.check_c4(self.root, self.cfg), [])


class NoLevelTaskNotified(NoLevelTask):
    NOTIFY = True

    def test_migrate_refusal_says_the_task_has_no_level(self):
        """Review R4-N2: not "level None does not exist"."""
        self.cfg["levels"] = copy.deepcopy(h.EXAMPLE_CONFIG["levels"])
        code, _, err = self.human("migrate", "T1", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertNotIn("None", err)
        self.assertIn("has no level and the new config has levels", err)
        self.assertIn("retype with --level", err)

    def test_retype_preview_and_notify_list_the_gates_that_stop_applying(self):
        """Review R4-N1: a retype with --level from a task with no level can withdraw a pending
        gate; the human sees that before confirming, on the tty and in the code message."""
        self.to_plan_gate()
        self.assertIn("plan", self.state()["pending"])
        self.cfg["levels"] = copy.deepcopy(h.EXAMPLE_CONFIG["levels"])
        argv = ("retype", "T1", "task", "--level", "L1", "--reason", "smaller")
        code, _, err = self.request(*argv)
        self.assertEqual(code, 0, err)
        msg = self.notified()[-1]
        self.assertIn("gates that stop applying: impl, plan", msg)
        self.assertIn("gates that start applying: none", msg)
        code, _, err = self.human(*argv)
        self.assertEqual(code, 0, err)
        self.assertIn("gates that stop applying: impl, plan", self.term.text())
        self.assertEqual(self.state()["level"], "L1")
        self.assertEqual(self.state()["pending"], {})
