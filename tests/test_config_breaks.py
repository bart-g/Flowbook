"""AC1: deliberate breaks in a fixture TOML config, one test each, each with a named error."""

from flowbook import config
from t05_fixtures import FixtureCase


class ValidFixture(FixtureCase):
    def test_valid_fixture_has_no_problems(self):
        _, problems = config.validate_project(self.project)
        self.assertEqual([], [str(p) for p in problems])


class Breaks(FixtureCase):
    def assertError(self, code):
        _, problems = config.validate_project(self.project)
        self.assertIn(code, self.codes(problems, "error"), [str(p) for p in problems])
        with self.assertRaises(config.ConfigError) as cm:
            config.load_config(self.project)
        self.assertIn(code, [p.code for p in cm.exception.problems])

    def test_01_unknown_top_level_key(self):
        self.edit("config.toml", "[authority]", "[authorty]")
        self.assertError("schema.unknown_key")

    def test_02_unknown_stage_key(self):
        self.edit("flows/feature.toml", "read_only = true\nmodel", "readonly = true\nmodel")
        self.assertError("schema.unknown_key")

    def test_03_gate_after_unknown_stage(self):
        self.edit("flows/feature.toml", 'plan = "after plan"', 'plan = "after planning"')
        self.assertError("gate.after_unknown_stage")

    def test_04_two_gates_after_one_stage(self):
        self.edit("flows/feature.toml", 'impl = { after = "review" }', 'impl = { after = "plan" }')
        self.assertError("gate.duplicate_after")

    def test_05_level_names_undeclared_gate(self):
        self.edit("config.toml", 'gates = ["ship"]', 'gates = ["ship", "deploy"]')
        self.assertError("level.unknown_gate")

    def test_06_default_level_missing(self):
        self.edit("config.toml", 'default = "L2"', 'default = "L9"')
        self.assertError("level.default_missing")

    def test_07_trigger_min_level_missing(self):
        self.edit("config.toml", 'min_level = "L3"', 'min_level = "L4"')
        self.assertError("trigger.unknown_level")

    def test_08_triggers_without_levels(self):
        text = (self.fb / "config.toml").read_text()
        start = text.index("[levels]")
        end = text.index("[authority]")
        (self.fb / "config.toml").write_text(text[:start] + text[end:])
        self.assertError("trigger.without_levels")

    def test_09_duplicate_stage_id(self):
        self.edit("flows/feature.toml", 'id = "review"', 'id = "plan"')
        self.assertError("stage.duplicate_id")

    def test_10_output_path_with_dotdot(self):
        self.edit("flows/feature.toml", 'path = "PLAN.md"', 'path = "../PLAN.md"')
        self.assertError("output.bad_path")

    def test_11_output_path_absolute(self):
        self.edit("flows/feature.toml", 'path = "PLAN.md"', 'path = "/tmp/PLAN.md"')
        self.assertError("output.bad_path")

    def test_12_fresh_set_empty(self):
        self.edit("flows/feature.toml", 'close = { requires = ["tests"] }\n', "")
        self.edit("flows/feature.toml", 'checks = ["tests"]\n', "")
        self.edit("flows/feature.toml", ', requires = ["tests"]', "")
        self.assertError("flow.fresh_set_empty")

    def test_13_stage_skill_missing(self):
        (self.fb / "stage_skills" / "test.md").unlink()
        self.assertError("skill.missing")

    def test_14_pack_skill_missing(self):
        self.edit("config.toml", 'skills_required = ["stage_skills/plan.md"]',
                  'skills_required = ["stage_skills/nope.md"]')
        self.assertError("pack.skill_missing")

    def test_15_toml_syntax(self):
        self.edit("config.toml", "version = 1", "version = = 1")
        self.assertError("config.parse")

    def test_16_wrong_type(self):
        self.edit("flows/review.toml", 'id = "context"\nskill = "stage_skills/context.md"\nread_only = true',
                  'id = "context"\nskill = "stage_skills/context.md"\nread_only = "yes"')
        self.assertError("schema.type")

    def test_17_bad_authority_value(self):
        self.edit("config.toml", 'post = "outbox"', 'post = "anyone"')
        self.assertError("schema.value")

    def test_18_wrong_version(self):
        self.edit("config.toml", "version = 1", "version = 2")
        self.assertError("schema.value")

    def test_19_missing_version(self):
        self.edit("config.toml", "version = 1\n", "")
        self.assertError("schema.missing")

    def test_20_missing_skill_field(self):
        self.edit("flows/review.toml", 'skill = "stage_skills/context.md"\n', "")
        self.assertError("schema.missing")

    def test_21_bad_stage_id(self):
        self.edit("flows/review.toml", 'id = "context"', 'id = "Context Stage"')
        self.assertError("stage.bad_id")

    def test_22_rounds_entry_unknown(self):
        self.edit("flows/feature.toml", 'entry = "execute"', 'entry = "build"')
        self.assertError("flow.entry_unknown_stage")

    def test_23_flow_level_unknown(self):
        path = self.fb / "flows" / "review.toml"
        path.write_text('levels = ["L7"]\n' + path.read_text())
        self.assertError("flow.unknown_level")

    def test_24_flow_in_two_places(self):
        self.append("config.toml", '\n[flows.review]\nstages = [{ id = "a", skill = "stage_skills/review.md", read_only = true }]\n')
        self.assertError("flow.duplicate")

    def test_25_bad_data_rule_pattern(self):
        self.edit("config.toml", 'pattern = "fixture-secret-[0-9]+"', 'pattern = "fixture-secret-[0-9+"')
        self.assertError("data_rule.bad_pattern")

    def test_26_rank_on_some_levels_only(self):
        self.edit("config.toml", '[levels.L1]\ngates = ["ship"]', '[levels.L1]\ngates = ["ship"]\nrank = 1')
        self.assertError("level.rank")

    def test_27_model_must_be_text(self):
        self.edit("flows/feature.toml", 'model = "opaque"', "model = 3")
        self.assertError("schema.type")

    def test_28_bad_session(self):
        self.edit("config.toml", 'session = "continue"', 'session = "forever"')
        self.assertError("schema.value")

    def test_29_lock_limit_zero(self):
        self.edit("config.toml", "app_build = 1", "app_build = 0")
        self.assertError("schema.value")

    def test_30_no_flows(self):
        for f in (self.fb / "flows").iterdir():
            f.unlink()
        self.assertError("schema.missing")


class Warnings(FixtureCase):
    def warnings(self):
        cfg, problems = config.validate_project(self.project)
        self.assertEqual([], self.codes(problems, "error"), [str(p) for p in problems])
        return [p for p in problems if p.severity == "warning"]

    def test_rerun_warning_names_check_and_stages(self):
        # confirm is no longer read_only, and does not declare "tests"
        self.edit("flows/feature.toml", 'read_only = true\nsession = "fresh"', 'session = "fresh"')
        found = [w for w in self.warnings() if w.code == "check.rerun"]
        self.assertEqual(1, len(found))
        self.assertIn("tests", found[0].message)
        self.assertIn("test", found[0].message)
        self.assertIn("confirm", found[0].message)

    def test_rerun_quiet_when_later_stage_redeclares_check(self):
        self.edit("flows/feature.toml", 'read_only = true\nsession = "fresh"',
                  'session = "fresh"\nchecks = ["tests"]')
        self.assertNotIn("check.rerun", [w.code for w in self.warnings()])

    def test_entry_after_fresh_set_stage(self):
        self.edit("flows/feature.toml", 'entry = "execute"', 'entry = "confirm"')
        self.assertIn("flow.entry_after_fresh", [w.code for w in self.warnings()])

    def test_gate_never_active(self):
        self.edit("config.toml", '[levels.L3]\ngates = ["plan", "impl", "ship", "findings"]',
                  '[levels.L3]\ngates = ["plan", "ship", "findings"]')
        self.assertIn("gate.never_active", [w.code for w in self.warnings()])


class Loader(FixtureCase):
    """AC4: one function returns the validated config as plain data."""

    def test_load_config_returns_plain_data(self):
        cfg = config.load_config(self.project)
        self.assertIsInstance(cfg, dict)
        self.assertEqual(1, cfg["version"])
        self.assertEqual({"feature", "review"}, set(cfg["flows"]))
        # gate short form is normalised (spec 6.1)
        self.assertEqual({"after": "plan"}, cfg["flows"]["feature"]["gates"]["plan"])
        self.assertEqual("opaque", cfg["flows"]["feature"]["stages"][0]["model"])

    def test_no_levels_mode_is_valid(self):
        text = (self.fb / "config.toml").read_text()
        text = text[: text.index("raise_triggers")] + text[text.index("session ="):]
        text = text[: text.index("[levels]")] + text[text.index("[authority]"):]
        (self.fb / "config.toml").write_text(text)
        cfg = config.load_config(self.project)
        self.assertNotIn("levels", cfg)

    def test_config_version_is_stable_sha256(self):
        a = config.config_version(config.load_config(self.project))
        b = config.config_version(config.load_config(self.project))
        self.assertEqual(a, b)
        self.assertEqual(64, len(a))

    def test_skill_override_wins(self):
        cfg = config.load_config(self.project)
        stage = cfg["flows"]["feature"]["stages"][0]
        path = config.resolve_skill(self.project, stage)
        self.assertEqual(self.fb / "skills" / "understand" / "SKILL.md", path)
        (self.fb / "skills" / "understand" / "SKILL.md").unlink()
        stage = dict(stage, skill="stage_skills/plan.md")
        self.assertEqual(self.fb / "stage_skills" / "plan.md", config.resolve_skill(self.project, stage))

    def test_missing_config_file(self):
        (self.fb / "config.toml").unlink()
        with self.assertRaises(config.ConfigError) as cm:
            config.load_config(self.project)
        self.assertEqual(["config.missing"], [p.code for p in cm.exception.problems])
