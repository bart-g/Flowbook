"""PBK (decision M2-15): the paid-build patterns are a key of the project config, pinned with the
config version, and the hook settings builder always takes them from there."""

import json
import os
import shlex
import subprocess
import sys
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from flowbook import config, ops  # noqa: E402
from flowbook.hooks import settings  # noqa: E402
from hooks_fixture import DEFAULT_AUTHORITY, pre, run_hook  # noqa: E402
from m1f_fixture import CliProject  # noqa: E402
from t05_fixtures import FixtureCase  # noqa: E402

TEMPLATE = config.PACKAGE_DIR / "templates" / "config.toml"


class Keyed:
    def key(self, value):
        """Set the key: a top-level TOML key stands above the first table."""
        self.edit("config.toml", "version = 1\n", f"version = 1\npaid_builds = {value}\n")


class Validation(Keyed, FixtureCase):
    def errors(self):
        return [p for p in config.validate_project(self.project)[1] if p.severity == "error"]

    def test_a_list_of_patterns_is_kept_as_written(self):
        self.key('["./release.sh*", "ship prod"]')
        self.assertEqual(config.load_config(self.project)["paid_builds"],
                         ["./release.sh*", "ship prod"])

    def test_an_empty_list_is_valid(self):
        self.key("[]")
        self.assertEqual(config.load_config(self.project)["paid_builds"], [])

    def test_wrong_types(self):
        good = (self.fb / "config.toml").read_text(encoding="utf-8")
        for value in ('"./release.sh"', "5", "true", '["a", 5]', '[["a"]]', '{ a = "b" }'):
            with self.subTest(value=value):
                (self.fb / "config.toml").write_text(good, encoding="utf-8")
                self.key(value)
                (p,) = self.errors()
                self.assertEqual((p.code, p.where, p.message),
                                 ("schema.type", "config.paid_builds", "must be a list of strings"))

    def test_a_pattern_that_cannot_work_is_an_error(self):
        """Blank matches nothing; a leading dash would be read as an option of the hook."""
        good = (self.fb / "config.toml").read_text(encoding="utf-8")
        for value in ('["ok", ""]', '["ok", "  "]', '["ok", "--prod"]', '["ok", " -x"]'):
            with self.subTest(value=value):
                (self.fb / "config.toml").write_text(good, encoding="utf-8")
                self.key(value)
                (p,) = self.errors()
                self.assertEqual((p.code, p.where), ("schema.value", "paid_builds[1]"))

    def test_a_list_too_long_for_a_command_line_is_an_error(self):
        """A hook command that cannot start denies nothing (review S1), so size is checked here."""
        one, whole = config.PAID_BUILD_MAX, config.PAID_BUILDS_MAX
        fits = ["x" * one]
        many = ["%04d" % i for i in range(whole)]
        for value, where, word in (
                (fits, None, None), (["ok", "x" * (one + 1)], "paid_builds[1]", str(one)),
                (["ok", "\u00e9" * (one // 2 + 1)], "paid_builds[1]", str(one)),   # bytes, not characters
                (["'" * one] * 9, "paid_builds", str(whole)),                     # as quoted
                (many, "paid_builds", str(whole)), (["ok", "a\0b"], "paid_builds[1]", "NUL")):
            with self.subTest(where=where, first=value[0][:5], n=len(value)):
                raw, _ = config.read_raw(self.project)
                found = config.validate(dict(raw, paid_builds=value))[1]
                self.assertEqual([(p.code, p.where) for p in found if p.severity == "error"],
                                 [("schema.value", where)] if where else [])
                if where:
                    self.assertIn(word, found[0].message)
                    self.assertLess(len(found[0].message), 300)

    def test_the_key_inside_a_table_is_not_lost_silently(self):
        self.edit("config.toml", "[budgets]\n", '[budgets]\npaid_builds = ["./release.sh"]\n')
        self.assertIn("schema.unknown_key", [p.code for p in self.errors()])


class Version(Keyed, CliProject):
    def test_a_config_without_the_key_gets_no_default(self):
        """A filled-in default would change the version of every existing project."""
        cfg = config.load_config(self.project)
        self.assertNotIn("paid_builds", cfg)
        self.assertNotIn("paid_builds", config.DEFAULTS)

    def test_a_change_needs_a_human_migrate(self):
        self.new_task()
        old = self.context().version
        self.key('["./release.sh*"]')
        new = self.context().version
        self.assertNotEqual(old, new)
        code, _, err = self.cli("stage", "start", "T1")
        self.assertEqual(code, 2)
        self.assertIn("a human must migrate it", err)
        self.migrate()
        self.assertEqual(self.cli("stage", "start", "T1")[0], 0)
        self.assertEqual(ops.load(self.context(), "T1")["config_version"], new)
        snapshot = json.loads((self.records / "config" / f"{new}.json").read_text())
        self.assertEqual(snapshot["paid_builds"], ["./release.sh*"])
        self.edit("config.toml", '["./release.sh*"]', "[]")
        self.assertNotIn(self.context().version, (old, new))

    def test_a_wrong_type_is_one_line(self):
        self.new_task()
        self.key("5")
        code, out, err = self.cli("stage", "start", "T1")
        self.assertEqual((code, out, len(err.splitlines())), (1, "", 1), err)
        self.assertIn("schema.type config.paid_builds: must be a list of strings", err)


class Builder(Keyed, FixtureCase):
    def build(self, **kw):
        return settings.worker_settings("T1", str(self.project), [str(self.project)], **kw)

    def patterns(self, built):
        words = shlex.split(built["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        return [v for k, v in zip(words, words[1:]) if k == "--paid-build"]

    def test_read_from_the_config_by_default(self):
        self.assertEqual(self.patterns(self.build()), [])
        self.key('["./release.sh*", "ship prod"]')
        self.assertEqual(self.patterns(self.build()), ["./release.sh*", "ship prod"])
        self.assertEqual(settings.config_paid_builds(str(self.project), "T1"),
                         ["./release.sh*", "ship prod"])

    def test_a_caller_can_add_but_not_leave_out(self):
        self.key('["a x", "b", "a x"]')
        for given, want in (((), ["a x", "b"]), (None, ["a x", "b"]), (["b"], ["a x", "b"]),
                            (["c", "b", "c"], ["a x", "b", "c"])):
            with self.subTest(given=given):
                self.assertEqual(self.patterns(self.build(paid_builds=given)), want)
                again = self.build(paid_builds=want)       # what the adapter does: rebuild
                self.assertEqual(self.patterns(again), want)

    def test_other_inputs_do_not_skip_the_config(self):
        self.key('["./release.sh*"]')
        built = self.build(authority=DEFAULT_AUTHORITY, records="/r", staging="/s")
        self.assertEqual(self.patterns(built), ["./release.sh*"])
        self.assertIn("--records /r --staging /s",
                      built["hooks"]["PreToolUse"][0]["hooks"][0]["command"])

    def test_a_command_too_long_to_start_is_refused(self):
        """Whatever made it long: the caller's own patterns are not checked by the config."""
        for extra in (["x" * settings.COMMAND_MAX], ["a\0b"]):
            with self.assertRaises(ValueError):
                self.build(paid_builds=extra)

    def test_the_longest_valid_list_starts(self):
        value, n = [], 0
        while n + config.PAID_BUILD_MAX + 20 < config.PAID_BUILDS_MAX:
            value.append(f"{len(value)}" + "x" * (config.PAID_BUILD_MAX - 1))
            n += config.PAID_BUILD_MAX + 20
        self.key(json.dumps(value))
        command = self.build()["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        done = subprocess.run(["/bin/sh", "-c", command], capture_output=True, text=True, timeout=60,
                              input=json.dumps(pre("Bash", {"command": "git push"}, "/")))
        self.assertIn('"deny"', done.stdout, done.stderr)

    def test_no_readable_config_no_settings(self):
        self.key("5")
        with self.assertRaises(config.ConfigError):
            self.build(authority=DEFAULT_AUTHORITY, records="/r")
        (self.fb / "config.toml").unlink()
        with self.assertRaises(config.ConfigError):
            self.build(authority=DEFAULT_AUTHORITY, records="/r")


class Pinned(Keyed, CliProject):
    """Review F1: a task keeps the patterns of its pinned config until a human migrates it."""

    def setUp(self):
        super().setUp()
        self.key('["./release.sh*", "ship prod"]')
        self.new_task()

    def patterns(self, task="T1", **kw):
        built = settings.worker_settings(task, str(self.project), [str(self.project)], **kw)
        words = shlex.split(built["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        got = [v for k, v in zip(words, words[1:]) if k == "--paid-build"]
        if not kw:
            self.assertEqual(settings.config_paid_builds(str(self.project), task), got)
        return got

    def live(self, value):
        path = self.fb / "config.toml"
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        path.write_text("".join(f"paid_builds = {value}\n" if ln.startswith("paid_builds") else ln
                                for ln in lines), encoding="utf-8")

    def test_a_removed_pattern_stays_until_the_human_migrates(self):
        self.live("[]")
        self.assertEqual(self.patterns(), ["./release.sh*", "ship prod"])
        self.assertEqual(self.patterns(authority=DEFAULT_AUTHORITY, records="/r", staging="/s"),
                         ["./release.sh*", "ship prod"])        # no input skips it
        self.migrate()
        self.assertEqual(self.patterns(), [])

    def test_a_removed_key_too(self):
        self.edit("config.toml", 'paid_builds = ["./release.sh*", "ship prod"]\n', "")
        self.assertEqual(self.patterns(), ["./release.sh*", "ship prod"])

    def test_an_added_pattern_holds_at_once(self):
        self.live('["new one", "ship prod"]')
        self.assertEqual(self.patterns(), ["new one", "ship prod", "./release.sh*"])

    def test_another_task_is_pinned_to_its_own_config(self):
        self.live('["new one"]')
        self.new_task("T2")
        self.assertEqual(self.patterns("T2"), ["new one"])

    def test_no_record_yet_uses_the_live_config(self):
        self.live('["new one"]')
        self.assertEqual(self.patterns("T9"), ["new one"])

    def test_a_pinned_config_that_cannot_be_read_gives_no_settings(self):
        """Never fall back to the live list alone."""
        (snap,) = (self.records / "config").glob("*.json")
        good = snap.read_text(encoding="utf-8")
        events = self.records / "tasks" / "T1" / "events.jsonl"
        for path, text in ((snap, good.replace("ship prod", "ship test")), (snap, None),
                           (events, events.read_text(encoding="utf-8").replace("T1", "T7", 1))):
            old = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name, text=text and text[:10]):
                if text is None:
                    path.unlink()
                else:
                    path.write_text(text, encoding="utf-8")
                with self.assertRaises(config.ConfigError) as cm:
                    self.patterns()
                self.assertIn("task.pinned_config T1", cm.exception.one_line())
            path.write_text(old, encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.patterns("t1")         # a file system may ignore case; the record does not


class EndToEnd(Keyed, CliProject):
    def test_the_hook_denies_a_run_listed_only_in_the_config(self):
        """From the config file to the deny, through the real hook program."""
        self.key('["./release.sh*"]')
        self.new_task()
        cwd = str(self.project)
        built = settings.worker_settings("T1", cwd, [cwd])
        words = shlex.split(built["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        args = words[words.index("pre-tool-use") + 1:]

        def run(command):
            return run_hook("pre-tool-use", pre("Bash", {"command": command}, cwd), *args).stdout
        self.assertIn("needs a one-use human approval", run("./release.sh"))
        self.assertEqual(run("./other.sh"), "")


class Template(unittest.TestCase):
    def test_the_key_is_shown_commented_and_works_when_uncommented(self):
        text = TEMPLATE.read_text(encoding="utf-8")
        self.assertNotIn("paid_builds", tomllib.loads(text))
        (line,) = [ln for ln in text.splitlines() if ln.startswith("# paid_builds = ")]
        raw = tomllib.loads(text.replace(line, line[2:]))
        self.assertTrue(raw["paid_builds"])
        problems = config.validate(dict(raw, flows={}))[1]
        self.assertEqual([p for p in problems if "paid_builds" in p.where], [])


if __name__ == "__main__":
    unittest.main()
