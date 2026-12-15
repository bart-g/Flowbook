"""T07 AC1a, AC1b, AC1c, AC2a, AC2d: levels are optional and user-defined, lowering is human-only,
`record raise` (plain and by signal), and path triggers on sensitive paths (spec §6.2, §6.3)."""

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import config, levels, ops  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import machine as M  # noqa: E402

PACKAGE = Path(config.__file__).resolve().parent

NO_LEVELS_TOML = """version = 1
[flows.docs]
gates = { draft-ok = { after = "draft", label = "Draft check" }, final = "after polish" }
[[flows.docs.stages]]
id = "draft"
skill = "{skill}"
outputs = [{{ path = "draft.md", required = true }}]
[[flows.docs.stages]]
id = "polish"
skill = "{skill}"
checks = ["spell"]
"""


def no_levels_config():
    return {"version": 1, "records": {"path": ".flowbook/records",
                                      "staging": ".flowbook/staging"},
            "flows": {"docs": {
                "stages": [
                    {"id": "draft", "skill": "s", "outputs": [{"path": "draft.md",
                                                               "required": True}]},
                    {"id": "polish", "skill": "s", "checks": ["spell"]}],
                "gates": {"draft-ok": {"after": "draft", "label": "Draft check"},
                          "final": {"after": "polish"}}}}}


class NoLevelsCustomGatesConfig(unittest.TestCase):
    """AC1a, clause 1: "A config with no levels and custom gates passes"."""

    def test_config_with_no_levels_and_custom_gates_passes_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = os.path.join(tmp, "SKILL.md")
            Path(skill).write_text("s\n")
            os.makedirs(os.path.join(tmp, ".flowbook"))
            Path(tmp, ".flowbook", "config.toml").write_text(
                NO_LEVELS_TOML.replace("{skill}", skill).replace("{{", "{").replace("}}", "}"))
            cfg, problems = config.validate_project(tmp)
            self.assertEqual([str(p) for p in problems if p.severity == "error"], [])
            self.assertNotIn("levels", cfg)
            self.assertEqual(cfg["flows"]["docs"]["gates"]["draft-ok"]["label"], "Draft check")


class NoLevelsTask(hh.Base):
    LEVEL = None

    def config(self):
        return no_levels_config()

    def test_every_declared_gate_is_active_and_labels_show(self):
        st = self.state()
        self.assertIsNone(st["level"])
        evs = h.run_stage(self.root, self.cfg, "T1", self.w, {"draft.md": "d"})
        self.assertEqual(evs[-1]["data"]["gate"], "draft-ok")
        task_md = Path(self.root, ".flowbook/records/tasks/T1/task.md").read_text()
        self.assertIn("GATE Draft check", task_md)
        self.assertIn("Draft check", Path(self.root, ".flowbook/records/board.md").read_text())
        code, _, err = self.human("approve", "T1")
        self.assertEqual(code, 0, err)
        self.assertIn("Draft check", self.term.text())
        h.run_stage(self.root, self.cfg, "T1", self.w, checks={"spell": "pass"})
        self.assertEqual(sorted(self.state()["pending"]), ["final"])

    def test_raise_and_lower_are_refused_without_levels(self):
        code, _, err = self.cli(["record", "raise", "T1", "--to", "L3", "--reason", "x"],
                                actor="worker:fb-w1")
        self.assertEqual(code, 2, err)
        self.assertIn("no levels", err)
        code, _, err = self.human("lower", "T1", "L1", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertIn("no levels", err)

    def test_level_on_create_is_refused(self):
        with self.assertRaises(M.Refused):
            h.new_task(self.m, "T2", self.repos, level="L2", flow="docs")


class CustomLevels(hh.Base):
    LEVEL = "low"

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["levels"] = {"high": {"gates": ["plan", "impl", "ship"], "rank": 2},
                         "low": {"gates": [], "rank": 1}, "default": "low"}
        return cfg

    def test_rank_orders_levels_and_an_empty_level_has_no_stops(self):
        self.go()
        self.go({"PLAN.md": "p"})
        self.assertEqual(self.state()["state"], "ready")         # "low" has no gates
        code, _, err = self.cli(["record", "raise", "T1", "--to", "high", "--reason", "auth"],
                                actor="worker:fb-w1")
        self.assertEqual(code, 0, err)
        tail = self.events()[-2:]
        self.assertEqual([e["type"] for e in tail], ["level.raised", "gate.requested"])
        self.assertEqual(tail[0]["actor"], h.WORKER)
        self.assertEqual(tail[1]["data"]["gate"], "plan")         # owed, asked at once (§8.4)


class DefaultLevels(unittest.TestCase):
    """M1-2: the default levels list the review gates."""

    def test_template_levels_include_review_gates(self):
        import tomllib
        raw = tomllib.loads((PACKAGE / "templates" / "config.toml").read_text())
        lv = raw["levels"]
        self.assertEqual(lv["default"], "L2")
        self.assertEqual(lv["L1"]["gates"], ["ship", "findings", "respond"])
        self.assertEqual(lv["L2"]["gates"], ["plan", "ship", "findings", "respond"])
        self.assertEqual(lv["L3"]["gates"], ["plan", "impl", "ship", "findings", "respond"])

    def test_default_review_flow_has_active_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".flowbook", "flows"))
            for src in (PACKAGE / "templates").rglob("*.toml"):
                rel = src.relative_to(PACKAGE / "templates")
                Path(tmp, ".flowbook", rel).write_text(src.read_text())
            _, problems = config.validate_project(tmp)
            never = [p for p in problems if p.code == "gate.never_active"]
            self.assertEqual(never, [])


class Lowering(hh.Base):
    """AC1b, clause 2: "lowering refused outside `wf human`"."""

    LEVEL = "L3"

    def test_lowering_is_refused_outside_human(self):
        before = self.raw_records()
        for actor in ("worker:fb-w1", "manager:mgr", "subagent:s1"):
            with self.subTest(actor=actor):
                code, _, err = self.cli(["record", "raise", "T1", "--to", "L1", "--reason",
                                         "x"], actor=actor)
                self.assertEqual(code, 2, err)
        for c in (self.m, self.w):
            with self.assertRaises(M.Refused):
                ops.append(c, "T1", "level.lowered", {"from": "L3", "to": "L1", "reason": "x"})
        with self.assertRaises(M.Refused):        # a human actor on the agent channel
            ops.append(h.ctx(self.root, self.cfg, h.HUMAN), "T1", "level.lowered",
                       {"from": "L3", "to": "L1", "reason": "x"})
        self.assertEqual(self.raw_records(), before)

    def test_lowering_through_human_works(self):
        code, _, err = self.human("lower", "T1", "L1", "--reason", "small")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual((ev["type"], ev["channel"], ev["data"]["to"]),
                         ("level.lowered", "tty", "L1"))

    def test_raise_above_the_top_is_refused(self):
        code, _, err = self.cli(["record", "raise", "T1", "--to", "L4", "--reason", "x"],
                                actor="worker:fb-w1")
        self.assertEqual(code, 2, err)


class Signals(hh.Base):
    LEVEL = "L1"

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["raise_triggers"] = ["unclear_root_cause",
                                 {"signal": "touches_migrations", "min_level": "L3"},
                                 {"signal": "small_doc", "min_level": "L1"}]
        return cfg

    def raise_(self, *argv, actor="worker:fb-w1"):
        return self.cli(["record", "raise", "T1", *argv], actor=actor)

    def test_string_signal_raises_one_level_written_by_the_cli(self):
        code, out, err = self.raise_("--signal", "unclear_root_cause")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual(ev["actor"], E.CLI_ACTOR)
        self.assertEqual((ev["data"]["from"], ev["data"]["to"]), ("L1", "L2"))
        self.assertEqual(ev["data"]["trigger"], {"signal": "unclear_root_cause"})
        self.assertIn("worker:fb-w1", ev["data"]["reason"])

    def test_min_level_signal_raises_to_min_level(self):
        code, _, err = self.raise_("--signal", "touches_migrations")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["level"], "L3")
        code, _, err = self.raise_("--signal", "unclear_root_cause")    # at the top
        self.assertEqual(code, 2, err)
        self.assertIn("top", err)

    def test_signal_that_would_not_raise_and_unknown_signal_are_refused(self):
        code, _, err = self.raise_("--signal", "small_doc")
        self.assertEqual(code, 2, err)
        code, _, err = self.raise_("--signal", "made_up")
        self.assertEqual(code, 2, err)
        self.assertIn("unclear_root_cause", err)
        self.assertEqual(self.state()["level"], "L1")

    def test_worker_of_another_task_cannot_report_a_signal(self):
        code, _, err = self.raise_("--signal", "unclear_root_cause", actor="worker:other")
        self.assertEqual(code, 2, err)

    def test_signal_and_to_together_are_refused(self):
        code, _, err = self.raise_("--signal", "unclear_root_cause", "--to", "L3")
        self.assertEqual(code, 2, err)


class PathTriggers(hh.Base):
    """AC1c, clause 3: "trigger on a sensitive path raises the level"."""

    LEVEL = "L1"

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["raise_triggers"] = [{"paths": ["src/billing/**"], "min_level": "L2"},
                                 {"paths": ["src/auth/**", "**/*.sql"], "min_level": "L3"},
                                 {"paths": ["other:src/**"], "min_level": "L3"}]
        return cfg

    def write(self, rel, text="x\n"):
        p = Path(self.root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_sensitive_path_raises_at_stage_done(self):
        ops.stage_start(self.w, "T1")
        self.write("src/billing/pay.py")
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        batch = ops.stage_done(self.w, "T1")
        self.assertEqual(batch[0]["type"], "level.raised")
        ev = batch[0]
        self.assertEqual(ev["actor"], E.CLI_ACTOR)
        self.assertEqual((ev["data"]["from"], ev["data"]["to"]), ("L1", "L2"))
        self.assertEqual(ev["data"]["trigger"]["paths"], ["src/billing/**"])
        self.assertEqual(ev["data"]["trigger"]["matched"], ["src/billing/pay.py"])
        self.assertEqual(self.state()["level"], "L2")

    def test_highest_trigger_wins_and_activates_the_gate_of_the_stage_just_done(self):
        self.go()                                                  # understand, L1
        ops.stage_start(self.w, "T1")                              # plan
        self.write("src/billing/pay.py")
        self.write("db/m/001.sql")
        h.write_stage_files(self.root, self.cfg, "T1", "plan", 1, {"PLAN.md": "p"})
        batch = ops.stage_done(self.w, "T1")
        self.assertEqual([e["type"] for e in batch][0], "level.raised")
        self.assertEqual(batch[0]["data"]["to"], "L3")
        self.assertEqual(batch[-1]["type"], "gate.requested")
        self.assertEqual(batch[-1]["data"]["gate"], "plan")       # active only from L2

    def test_no_match_no_raise_and_a_trigger_never_lowers(self):
        ops.stage_start(self.w, "T1")
        self.write("src/app/main.py")
        self.write("src/other.txt")             # "other:src/**" is for repo id "other" only
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        batch = ops.stage_done(self.w, "T1")
        self.assertNotIn("level.raised", [e["type"] for e in batch])

    def test_already_at_min_level_no_raise(self):
        self.cli(["record", "raise", "T1", "--to", "L3", "--reason", "x"], actor="worker:fb-w1")
        ops.stage_start(self.w, "T1")
        self.write("src/billing/pay.py")
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        batch = ops.stage_done(self.w, "T1")
        self.assertNotIn("level.raised", [e["type"] for e in batch])
        self.assertEqual(self.state()["level"], "L3")


class RenamesOutOfASensitiveFolder(hh.Base):
    """Review S1: a rename lists both the old and the new path, whatever git's rename detection
    or the user's `diff.renames` setting says."""

    LEVEL = False

    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["raise_triggers"] = [{"paths": ["src/auth/**"], "min_level": "L3"}]
        return cfg

    def setUp(self):
        super().setUp()
        p = Path(self.root, "src/auth/secret.py")
        p.parent.mkdir(parents=True)
        p.write_text("KEY_NAME = 'x'\n" * 20)
        h.git(self.root, "add", "-A")
        h.git(self.root, "commit", "-q", "-m", "auth")
        base = h.git(self.root, "rev-parse", "HEAD").stdout.strip()
        h.new_task(self.m, "T1", [dict(self.repos[0], base=base)], level="L1")

    def end_stage(self):
        h.write_stage_files(self.root, self.cfg, "T1", "understand", 1)
        return [(e["type"], e["data"].get("to")) for e in ops.stage_done(self.w, "T1")
                if e["type"] == "level.raised"]

    def test_git_mv_out_of_the_folder_raises(self):
        ops.stage_start(self.w, "T1")
        Path(self.root, "lib").mkdir()
        h.git(self.root, "mv", "src/auth/secret.py", "lib/secret.py")
        self.assertEqual(self.end_stage(), [("level.raised", "L3")])

    def test_plain_move_raises_with_any_rename_setting(self):
        for setting in ("true", "copies"):
            h.git(self.root, "config", "diff.renames", setting)
        ops.stage_start(self.w, "T1")
        Path(self.root, "lib").mkdir()
        os.rename(os.path.join(self.root, "src/auth/secret.py"),
                  os.path.join(self.root, "lib/secret.py"))
        self.assertEqual(self.end_stage(), [("level.raised", "L3")])


class Globs(unittest.TestCase):
    def test_double_star(self):
        m = levels.glob_match
        self.assertTrue(m("src/billing/**", "src/billing/a.py"))
        self.assertTrue(m("src/billing/**", "src/billing/x/y/a.py"))
        self.assertFalse(m("src/billing/**", "src/billingx/a.py"))
        self.assertFalse(m("src/billing/**", "lib/src/billing/a.py"))
        self.assertTrue(m("**/*.sql", "a.sql"))
        self.assertTrue(m("**/*.sql", "db/m/001.sql"))
        self.assertFalse(m("*.sql", "db/001.sql"))
        self.assertTrue(m("src/*/x.py", "src/a/x.py"))
        self.assertFalse(m("src/*/x.py", "src/a/b/x.py"))
        self.assertTrue(m("a?c", "abc"))
        self.assertFalse(m("a.c", "abc"))


if __name__ == "__main__":
    unittest.main()
