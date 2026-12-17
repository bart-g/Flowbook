"""T11 AC1, AC3: the brief holds every field of spec §11.1 and §5.

Each test checks one field on the full brief, then checks that the same test would fail on a brief
rendered with that field left out (the field's value blanked in the template).
"""

import copy
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import brief_fixture as fx  # noqa: E402
from flowbook import brief  # noqa: E402
from flowbook import machine as M  # noqa: E402


def has(pattern):
    rx = re.compile(pattern, re.M)
    return lambda text: rx.search(text) is not None


def all_of(*preds):
    return lambda text: all(p(text) for p in preds)


def none_of(*preds):
    return lambda text: not any(p(text) for p in preds)


class FieldTest(unittest.TestCase):
    """Base: the fixture brief and the brief without one field."""

    @classmethod
    def setUpClass(cls):
        cls.st, cls.cfg = fx.state()
        cls.values = brief.fields(cls.st, cls.cfg)
        cls.text = brief.render(cls.st, cls.cfg)

    def without(self, field):
        values = dict(self.values, **{field: ""})
        return brief.fill(brief.default_template(), values)

    def check_field(self, field, pred):
        self.assertIn(field, brief.FIELDS)
        self.assertTrue(pred(self.text), f"field {field} not found in the brief:\n{self.text}")
        self.assertFalse(pred(self.without(field)),
                         f"the check for {field} still passes when the field is missing")


class SpecElevenOne(FieldTest):
    """§11.1, in order."""

    def test_field_order_matches_spec(self):
        self.assertEqual(brief.FIELDS, (
            "task", "stage", "attempt", "round", "level", "goal", "criteria", "output", "repos",
            "staging", "skill", "contract", "session", "authority", "previous", "answers",
            "corrections", "report"))
        tpl = brief.default_template()
        idx = [tpl.index("${" + f + "}") for f in brief.FIELDS]
        self.assertEqual(idx, sorted(idx), "the default template must keep the §11.1 order")

    def test_01_task_id_and_title(self):
        self.check_field("task", has(r"^# Brief: T7 — Add a CSV export$"))

    def test_02_flow_stage_and_position(self):
        self.check_field("stage", has(r"^Stage: feature · plan \(stage 2 of 5\)$"))

    def test_03_attempt(self):
        self.check_field("attempt", has(r"^Attempt: 2$"))

    def test_04_round(self):
        self.check_field("round", has(r"^Round: 1$"))

    def test_05_level_and_active_gates_with_this_stage_marked(self):
        self.check_field("level", all_of(
            has(r"^Level: L2 · active gates: plan \(the gate after this stage\), "
                r"ship \(\"Ship it\"\)$"),
            none_of(has(r"active gates:.*impl"))))

    def test_06_goal(self):
        self.check_field("goal", has(r"^Users can export the stock list as CSV\.$"))

    def test_07_acceptance_criteria(self):
        self.check_field("criteria", all_of(has(r"^1\. The export has one row per item\.$"),
                                            has(r"^2\. The header names every column\.$")))

    def test_08_output(self):
        self.check_field("output", has(r"^Code and tests in the home repo\.$"))

    def test_09_repos_with_worktree_and_branch(self):
        self.check_field("repos", has(r"^- home \(home repo\): branch t7-export, "
                                      r"worktree /work/home$"))

    def test_10_staging_folder_for_this_attempt(self):
        self.check_field("staging", has(r"^/work/home/\.flowbook/staging/T7/plan-2/$"))

    def test_11_stage_skill_path(self):
        self.check_field("skill", has(r"^skills/plan/SKILL\.md, found under \.flowbook/ in the main "
                                      r"checkout, else in the flowbook package\. A project file "
                                      r"\.flowbook/skills/plan/SKILL\.md wins over it\.$"))

    def test_12_output_contract(self):
        self.check_field("contract", all_of(has(r"^- PLAN\.md: required"),
                                            has(r"^Handoff fields"), has(r"^Checks"),
                                            has(r"^Read only: ")))

    def test_13_session_mode_and_budget(self):
        self.check_field("session", all_of(has(r"^Session: fresh$"),
                                           has(r"^Budget: context 50%, steps 12\.")))

    def test_14_authority(self):
        self.check_field("authority", all_of(
            has(r"^- commit: human — "), has(r"^- push: agent — "),
            has(r"^- open a change request: human — "), has(r"^- post: outbox — "),
            has(r"^- paid build: approval — ")))

    def test_15_previous_handoff(self):
        self.check_field("previous", all_of(
            has(r"^From plan attempt 1\. Full file: tasks/T7/evidence/plan-1/handoff\.md in the "
                r"records folder \(\.flowbook/records, in the main checkout\)\.$"),
            has(r"^Done: Wrote half of the plan\.$"),
            has(r"^Next: Finish the test part of the plan\.$")))

    def test_16_answered_questions(self):
        self.check_field("answers", all_of(
            has(r"^- Q1: Keep the old column order\? — Yes, keep it\.$"),
            none_of(has(r"Still open, never answered"))))

    def test_17_open_corrections(self):
        self.check_field("corrections", has(
            r"^- 2026-12-01: Wrote to the records -> Write only to the staging folder$"))

    def test_18_report_format(self):
        self.check_field("report", has(r"^    STATUS: .+\n    DONE: .+\n    NEXT: .+$"))


class SpecFive(FieldTest):
    """§5.1 stage definition fields, plus the §5.2, §5.3 and §5.5 rules a worker must follow."""

    def test_id(self):
        self.check_field("stage", has(r"^Stage: .* · plan \("))

    def test_skill(self):
        self.check_field("skill", has(r"^skills/plan/SKILL\.md, "))

    def test_outputs_required_optional_and_at(self):
        self.check_field("contract", all_of(
            has(r"^- PLAN\.md: required, must not be empty; kept in this attempt's evidence "
                r"folder$"),
            has(r"^- plan\.md: optional; kept at the task root$")))

    def test_handoff_fields_and_format(self):
        self.check_field("contract", all_of(
            has(r"^Handoff fields: write handoff\.md in the staging folder, one level-2 heading "
                r"per field, each with a non-empty body: Status, Done, Next, "
                r"Acceptance criteria\.$"),
            has(r"^Status is done or split\.")))

    def test_checks(self):
        self.check_field("contract", has(r"^Checks to record with a pass or fail result before "
                                         r"stage done: lint\.$"))

    def test_read_only(self):
        self.check_field("contract", has(r"^Read only: yes\. "))

    def test_session(self):
        self.check_field("session", has(r"^Session: fresh$"))

    def test_budget_and_split(self):
        self.check_field("session", all_of(has(r"^Budget: context 50%, steps 12\."),
                                           has(r"Status split")))


class Variants(unittest.TestCase):
    """Cases the main fixture does not cover."""

    def test_first_attempt_has_no_previous_handoff_answers_or_corrections(self):
        cfg = copy.deepcopy(fx.CONFIG)
        evs = fx.events(cfg)[:3]
        st = M.fold(evs, lambda v: cfg)
        st["task"] = fx.TASK
        text = brief.render(st, cfg)
        self.assertRegex(text, r"(?m)^Stage: feature · understand \(stage 1 of 5\)$")
        self.assertRegex(text, r"(?m)^Level: L2 · active gates: plan, ship \(\"Ship it\"\)$")
        self.assertRegex(text, r"(?m)^None\. This is the first stage attempt of the task\.$")
        self.assertRegex(text, r"(?m)^Read only: yes\. ")
        self.assertRegex(text, r"(?m)^Checks to record .*: none\.$")
        self.assertRegex(text, r"(?m)^Handoff fields: .*: Status, Done, Next\.$")
        self.assertRegex(text, r"(?m)^Budget: context 70%, steps none\.")  # project budgets
        self.assertRegex(text, r"(?m)^Session: continue$")

    def test_no_levels_mode(self):
        cfg = copy.deepcopy(fx.CONFIG)
        del cfg["levels"]
        st, cfg = fx.state(cfg, level=None)
        text = brief.render(st, cfg)
        self.assertRegex(text, r"(?m)^Level: none · active gates: plan \(the gate after this "
                               r"stage\), impl, ship \(\"Ship it\"\)$")

    def test_level_with_no_gates(self):
        cfg = copy.deepcopy(fx.CONFIG)
        cfg["levels"]["L0"] = {"gates": []}
        st, cfg = fx.state(cfg, level="L0")
        self.assertRegex(brief.render(st, cfg), r"(?m)^Level: L0 · active gates: none$")

    def test_authority_defaults_when_config_has_none(self):
        cfg = copy.deepcopy(fx.CONFIG)
        del cfg["authority"]
        st, cfg = fx.state(cfg)
        text = brief.render(st, cfg)
        for line in ("commit: human", "push: human", "open a change request: human",
                     "post: outbox", "paid build: approval"):
            self.assertRegex(text, rf"(?m)^- {line} — ")

    def test_relayed_answer_is_marked(self):
        st, cfg = fx.state()
        st["questions"]["1"]["relayed"] = True
        self.assertRegex(brief.render(st, cfg), r"(?m)^- Q1: .* — relayed by the manager "
                                                r"\(not proof\): Yes, keep it\.$")

    def test_refused_when_no_attempt_runs(self):
        st, cfg = fx.state()
        st["running"] = None
        with self.assertRaises(brief.Refused):
            brief.render(st, cfg)


if __name__ == "__main__":
    unittest.main()
