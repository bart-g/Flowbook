"""wf check: the C1..C12 table, the S1..S8 map, and the checks T05 builds (C1, C7, C8, C9, C10, C11)."""

import io
import json
import shutil
from contextlib import redirect_stdout
from pathlib import Path

from flowbook import cli, config, invariants
from t05_fixtures import FixtureCase, GitFixtureCase

APPENDIX_A = Path(__file__).resolve().parent / "fixtures" / "events_appendix_a.jsonl"


def run_cli(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


class Tables(FixtureCase):
    def test_every_spec_invariant_is_listed(self):
        self.assertEqual([f"C{i}" for i in range(1, 13)], list(invariants.CHECKS))
        for cid, entry in invariants.CHECKS.items():
            self.assertTrue(entry.run is not None or entry.waits_for, cid)

    def test_s1_to_s8_are_mapped(self):
        self.assertEqual([f"S{i}" for i in range(1, 9)], list(invariants.S_CHECKS))
        self.assertEqual("C8", invariants.S_CHECKS["S1"].maps_to)
        self.assertEqual("C7", invariants.S_CHECKS["S3"].maps_to)
        for sid in ("S2", "S4", "S5", "S6", "S7", "S8"):
            self.assertEqual("T23", invariants.S_CHECKS[sid].maps_to, sid)


class CheckVerb(GitFixtureCase):
    def test_valid_project_passes(self):
        code, out = run_cli("check", "--dir", str(self.project))
        self.assertEqual(0, code, out)
        self.assertNotIn("ERROR", out)

    def test_break_fails_with_named_code(self):
        (self.fb / "stage_skills" / "test.md").unlink()
        code, out = run_cli("check", "--dir", str(self.project))
        self.assertEqual(1, code)
        self.assertIn("ERROR skill.missing", out)

    def test_warning_does_not_fail(self):
        self.edit("flows/feature.toml", 'read_only = true\nsession = "fresh"', 'session = "fresh"')
        code, out = run_cli("check", "--dir", str(self.project))
        self.assertEqual(0, code, out)
        self.assertIn("WARN check.rerun", out)


class C1Chain(FixtureCase):
    def put_events(self, text):
        folder = self.fb / "records" / "tasks" / "T01"
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text(text, encoding="utf-8")

    def c1(self):
        cfg = config.load_config(self.project)
        return invariants.check_c1(self.project, cfg)

    def test_appendix_a_verifies(self):
        self.put_events(APPENDIX_A.read_text(encoding="utf-8"))
        self.assertEqual([], [str(p) for p in self.c1()])

    def test_edited_attempt_fails_at_seq_3(self):
        self.put_events(APPENDIX_A.read_text(encoding="utf-8").replace('"attempt":1', '"attempt":2'))
        problems = self.c1()
        self.assertEqual(["C1.chain"], [p.code for p in problems])
        self.assertIn("seq 3", problems[0].message)

    def test_seq_gap(self):
        lines = APPENDIX_A.read_text(encoding="utf-8").splitlines(keepends=True)
        self.put_events(lines[0] + lines[2])
        self.assertIn("C1.chain", [p.code for p in self.c1()])

    def test_unknown_type_is_a_warning(self):
        line = json.loads(APPENDIX_A.read_text(encoding="utf-8").splitlines()[0])
        line["type"] = "task.invented"
        del line["hash"]
        line["hash"] = invariants.event_hash(line)
        self.put_events(invariants.canonical(line).decode() + "\n")
        problems = self.c1()
        self.assertEqual(["C1.unknown_type"], [p.code for p in problems])
        self.assertEqual("warning", problems[0].severity)


class C9C10Git(GitFixtureCase):
    def run_checks(self):
        cfg = config.load_config(self.project)
        return invariants.check_c9(self.project, cfg) + invariants.check_c10(self.project, cfg)

    def test_good_setup_passes(self):
        self.assertEqual([], [str(p) for p in self.run_checks()])

    def test_records_not_ignored(self):
        (self.project / ".gitignore").write_text(".flowbook/staging/\n")
        self.assertIn("C9.not_ignored", [p.code for p in self.run_checks()])

    def test_records_gitignore_incomplete(self):
        (self.records / ".gitignore").write_text(".lock\n")
        self.assertIn("C9.records_gitignore", [p.code for p in self.run_checks()])

    def test_records_not_a_repo(self):
        shutil.rmtree(self.records / ".git")
        self.assertIn("C9.records_not_repo", [p.code for p in self.run_checks()])

    def test_uncommitted_records_warn(self):
        (self.records / "board.md").write_text("x\n")
        problems = self.run_checks()
        self.assertEqual(["C10.uncommitted"], [p.code for p in problems])
        self.assertEqual("warning", problems[0].severity)


class C11Snapshots(FixtureCase):
    def setUp(self):
        super().setUp()
        self.cfg = config.load_config(self.project)
        self.version = config.config_version(self.cfg)
        lines = APPENDIX_A.read_text(encoding="utf-8").splitlines()
        first = json.loads(lines[0])
        first["data"]["config_version"] = self.version
        del first["hash"]
        first["hash"] = invariants.event_hash(first)
        folder = self.fb / "records" / "tasks" / "T01"
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text(invariants.canonical(first).decode() + "\n")
        self.snapdir = self.fb / "records" / "config"
        self.snapdir.mkdir()

    def test_snapshot_matches(self):
        (self.snapdir / f"{self.version}.json").write_bytes(invariants.canonical(self.cfg))
        self.assertEqual([], invariants.check_c11(self.project, self.cfg))

    def test_snapshot_missing(self):
        self.assertEqual(["C11.missing"], [p.code for p in invariants.check_c11(self.project, self.cfg)])

    def test_snapshot_changed(self):
        changed = dict(self.cfg, session="fresh")
        (self.snapdir / f"{self.version}.json").write_bytes(invariants.canonical(changed))
        self.assertEqual(["C11.mismatch"], [p.code for p in invariants.check_c11(self.project, self.cfg)])
