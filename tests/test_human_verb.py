"""T07 AC2b, AC6: `flowbook human` holds every human-only action (spec §7.1, §11.2), each through
the human channel. Here the channel is the tty one with a fake terminal; the last class drives the
real `/dev/tty` of a pseudo-terminal."""

import copy
import os
import pty
import re
import select
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import human_helpers as hh  # noqa: E402
import record_helpers as h  # noqa: E402
from flowbook import events as E  # noqa: E402
from flowbook import ops, outbox  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def types(evs):
    return [e["type"] for e in evs]


class GateAnswers(hh.Base):
    LEVEL = "L3"

    def test_approve_names_the_gate_or_takes_the_one_pending(self):
        self.to_plan_gate()
        code, out, err = self.human("approve", "T1", "--comment", "fine")
        self.assertEqual(code, 0, err)
        self.assertIn("plan", out)
        ev = self.events()[-1]
        self.assertEqual(ev["data"]["answer"], "yes")
        self.assertEqual(ev["data"]["comment"], "fine")
        self.assertEqual(self.state()["cursor_stage"], "execute")
        self.assertIn("gate: plan", self.term.text())       # the preview names the gate

    def test_approve_a_gate_that_is_not_pending_is_refused(self):
        self.to_plan_gate()
        code, _, err = self.human("approve", "T1", "impl")
        self.assertEqual(code, 2, err)

    def test_changes_and_back(self):
        self.to_plan_gate()
        code, _, err = self.human("changes", "T1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["cursor_stage"], "plan")
        self.go({"PLAN.md": "plan v2"})
        code, _, err = self.human("back", "T1", "understand", "--comment", "rethink")
        self.assertEqual(code, 0, err)
        st = self.state()
        self.assertEqual((st["state"], st["cursor_stage"]), ("ready", "understand"))
        self.assertEqual(self.events()[-1]["data"]["back_to"], "understand")

    def test_lower_withdraws_a_gate_that_is_no_longer_active(self):
        self.to_plan_gate()
        self.human("approve", "T1")
        self.go()                                                 # execute
        self.go({"review-findings.md": "ok"})                    # review -> gate impl (L3)
        self.assertEqual(sorted(self.state()["pending"]), ["impl"])
        code, _, err = self.human("lower", "T1", "L2", "--reason", "smaller than thought")
        self.assertEqual(code, 0, err)
        tail = self.events()[-2:]
        self.assertEqual(types(tail), ["level.lowered", "gate.withdrawn"])
        self.assertEqual(tail[1]["data"], {"gate": "impl", "reason": "level_lowered"})
        st = self.state()
        self.assertEqual((st["level"], st["state"], st["cursor_stage"]), ("L2", "ready", "test"))

    def test_lower_to_the_same_level_is_refused(self):
        code, _, err = self.human("lower", "T1", "L3", "--reason", "x")    # the task is at L3
        self.assertEqual(code, 2, err)
        self.assertIn("wrong way", err)
        self.assertNotIn("Type ", self.term.text())          # refused before the challenge


class OtherActions(hh.Base):
    def test_post_approves_named_drafts(self):
        d = os.path.join(self.root, ".flowbook", "staging", "T1")
        os.makedirs(d)
        for name in ("a.md", "b.md", "c.md"):
            with open(os.path.join(d, name), "w") as f:
                f.write(name)
            outbox.add(self.m, "T1", name, "change-request-comment")
        code, out, err = self.human("post", "T1", "1", "3")
        self.assertEqual(code, 0, err)
        self.assertIn("approved drafts 1, 3", out)
        self.assertEqual({k: o["state"] for k, o in self.state()["outbox"].items()},
                         {"1": "approved", "2": "drafted", "3": "approved"})
        ev = self.events()[-1]
        self.assertEqual((ev["channel"], ev["actor"]["kind"]), ("tty", "human"))

    def test_cancel_a_running_task(self):
        ops.stage_start(self.w, "T1")
        code, _, err = self.human("cancel", "T1", "--reason", "not needed")
        self.assertEqual(code, 0, err)
        self.assertEqual(types(self.events()[-2:]), ["attempt.aborted", "task.cancelled"])
        self.assertEqual(self.state()["resolution"], "cancelled")

    def test_reopen_after_cancel(self):
        self.human("cancel", "T1", "--reason", "x")
        code, _, err = self.human("reopen", "T1", "--entry", "plan", "--reason", "needed after all")
        self.assertEqual(code, 0, err)
        st = self.state()
        self.assertEqual((st["state"], st["round"], st["cursor_stage"]), ("ready", 2, "plan"))
        self.assertEqual(self.events()[-1]["data"]["repos"], self.repos)

    def test_criteria(self):
        code, _, err = self.human("criteria", "T1", "--criteria", "a works", "--criteria",
                                  "b works", "--reason", "scope")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["criteria"], ["a works", "b works"])

    def test_supersede(self):
        code, _, err = self.human("supersede", "T1", "T9", "--reason", "replaced")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual(ev["data"]["resolution"], "superseded")
        self.assertEqual(ev["data"]["superseded_by"], "T9")
        self.assertEqual(self.state()["resolution"], "superseded")

    def test_answer(self):
        ops.append(self.w, "T1", "question.asked", {"n": 1, "text": "which?", "options": ["a"],
                                                    "recommendation": "a"})
        code, _, err = self.human("answer", "T1", "1", "a,", "with", "care")
        self.assertEqual(code, 0, err)
        q = self.state()["questions"]["1"]
        self.assertEqual((q["answered"], q["answer"], q["relayed"]), (True, "a, with care", False))

    def test_unknown_task_is_refused(self):
        code, _, err = self.human("cancel", "T5", "--reason", "x")
        self.assertEqual(code, 2, err)


class Migrate(hh.Base):
    def test_migrate_repins_and_requests_a_newly_active_gate(self):
        self.to_plan_gate()
        self.human("approve", "T1")
        self.go()                                                 # execute
        self.go({"review-findings.md": "ok"})                    # review: no impl gate at L2
        self.cfg["levels"]["L2"]["gates"] = ["plan", "impl", "ship"]   # live config changes
        st = self.state()
        old = st["config_version"]
        with self.assertRaises(ops.Refused):                    # pinned version differs
            ops.stage_start(h.ctx(self.root, self.cfg, h.WORKER), "T1")
        code, _, err = self.human("migrate", "T1", "--reason", "impl at L2 now")
        self.assertEqual(code, 0, err)
        tail = self.events()[-2:]
        self.assertEqual(types(tail), ["task.config_migrated", "gate.requested"])
        self.assertEqual(tail[0]["data"]["from"], old)
        self.assertEqual(tail[1]["data"]["gate"], "impl")
        new = tail[0]["data"]["to"]
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".flowbook/records/config",
                                                    f"{new}.json")))
        self.assertEqual(self.state()["state"], "gate")

    def test_migrate_withdraws_a_gate_the_new_config_makes_inactive(self):
        self.to_plan_gate()
        self.cfg["levels"]["L2"]["gates"] = ["ship"]
        code, _, err = self.human("migrate", "T1", "--reason", "no plan gate")
        self.assertEqual(code, 0, err)
        self.assertEqual(types(self.events()[-2:]), ["task.config_migrated", "gate.withdrawn"])
        self.assertEqual(self.state()["state"], "ready")

    def test_migrate_refused_when_the_stage_list_changed(self):
        self.cfg["flows"]["task"]["stages"].insert(1, {"id": "design", "skill": "s/SKILL.md"})
        code, _, err = self.human("migrate", "T1", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertIn("retype", err)


QUICK = {
    "stages": [
        {"id": "understand", "skill": "skills/understand/SKILL.md"},
        {"id": "plan", "skill": "skills/plan/SKILL.md",
         "outputs": [{"path": "PLAN.md", "required": True}]},
        {"id": "execute", "skill": "skills/execute/SKILL.md", "checks": ["tests"]},
    ],
    "gates": {"plan": {"after": "plan"}},
    "levels": ["L1", "L2"],
}


class Retype(hh.Base):
    def config(self):
        cfg = copy.deepcopy(h.EXAMPLE_CONFIG)
        cfg["flows"]["quick"] = copy.deepcopy(QUICK)
        return cfg

    def test_retype_carries_a_fresh_yes(self):
        self.to_plan_gate()
        self.human("approve", "T1")
        code, _, err = self.human("retype", "T1", "quick", "--reason", "smaller")
        self.assertEqual(code, 0, err)
        ev = self.events()[-1]
        self.assertEqual(ev["type"], "task.retyped")
        self.assertEqual((ev["data"]["from_flow"], ev["data"]["to_flow"], ev["data"]["cursor"],
                          ev["data"]["carried"]), ("task", "quick", "execute", ["plan"]))
        st = self.state()
        self.assertEqual((st["flow"], st["cursor_stage"], st["state"]),
                         ("quick", "execute", "ready"))

    def test_retype_asks_again_when_the_yes_is_stale(self):
        self.to_plan_gate()
        self.human("approve", "T1")
        h.edit(self.root, "# changed")
        code, _, err = self.human("retype", "T1", "quick", "--reason", "smaller")
        self.assertEqual(code, 0, err)
        tail = self.events()[-2:]
        self.assertEqual(types(tail), ["task.retyped", "gate.requested"])
        self.assertEqual(tail[0]["data"]["carried"], [])
        self.assertEqual((tail[1]["data"]["gate"], tail[1]["data"]["resume_cursor"]),
                         ("plan", "execute"))

    def test_retype_withdraws_pending_gates_first(self):
        self.to_plan_gate()
        code, _, err = self.human("retype", "T1", "quick", "--reason", "x")
        self.assertEqual(code, 0, err)
        evs = self.events()
        self.assertEqual(types(evs[-3:]), ["gate.withdrawn", "task.retyped", "gate.requested"])
        self.assertEqual(evs[-3]["data"]["reason"], "retyped")

    def test_retype_needs_a_level_the_new_flow_supports(self):
        self.m2 = h.ctx(self.root, self.cfg, h.MANAGER)
        h.new_task(self.m2, "T2", self.repos, level="L3")
        code, _, err = self.human("retype", "T2", "quick", "--reason", "x")
        self.assertEqual(code, 2, err)
        self.assertIn("--level", err)
        code, _, err = self.human("retype", "T2", "quick", "--level", "L2", "--reason", "x")
        self.assertEqual(code, 0, err)
        evs = self.events("T2")
        lowered = next(e for e in evs if e["type"] == "level.lowered")
        self.assertEqual(lowered["data"], {"from": "L3", "to": "L2", "reason": "retyped"})
        self.assertEqual(lowered["channel"], "tty")
        self.assertEqual(self.state("T2")["level"], "L2")

    def test_retype_with_made_up_cursor_or_carried_is_refused(self):
        """Review finding R4: the machine checks cursor and carried against §8.5 itself."""
        self.to_plan_gate()
        st = self.state()
        for cursor, carried in (("execute", ["plan"]), ("understand", [])):
            with self.subTest(cursor=cursor, carried=carried):
                with self.assertRaisesRegex(ops.Refused, "8.5"):
                    ops.append(self.hu, "T1", "task.retyped", {
                        "from_flow": "task", "to_flow": "quick", "cursor": cursor,
                        "carried": carried, "config_version": st["config_version"],
                        "reason": "x"})

    def test_retype_after_changes_reruns_the_sent_back_stage(self):
        """M1-6 (review S3): only stages before the old cursor count as done."""
        self.to_plan_gate()
        self.assertEqual(self.human("changes", "T1")[0], 0)          # cursor back to plan
        code, _, err = self.human("retype", "T1", "quick", "--reason", "x")
        self.assertEqual(code, 0, err)
        ev = next(e for e in reversed(self.events()) if e["type"] == "task.retyped")
        self.assertEqual((ev["data"]["cursor"], ev["data"]["carried"]), ("plan", []))
        self.assertEqual(self.state()["cursor_stage"], "plan")

    def test_retype_after_back_reruns_from_the_back_stage(self):
        self.to_plan_gate()
        self.assertEqual(self.human("back", "T1", "understand")[0], 0)
        code, _, err = self.human("retype", "T1", "quick", "--reason", "x")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.state()["cursor_stage"], "understand")

    def test_retype_refused_while_running(self):
        ops.stage_start(self.w, "T1")
        code, _, err = self.human("retype", "T1", "quick", "--reason", "x")
        self.assertEqual(code, 2, err)


CONFIG_TOML = """version = 1
[records]
path = ".flowbook/records"
staging = ".flowbook/staging"

[levels]
default = "L2"
[levels.L2]
gates = ["plan"]

[flows.task]
gates = {{ plan = "after plan" }}
[[flows.task.stages]]
id = "understand"
skill = "{skill}"
read_only = true
[[flows.task.stages]]
id = "plan"
skill = "{skill}"
read_only = true
outputs = [{{ path = "PLAN.md", required = true }}]
checks = ["tests"]
"""


class RealTerminal(unittest.TestCase):
    """`python -m flowbook human approve T1` in a child whose controlling terminal is a pty: the
    challenge goes to /dev/tty and is typed back there."""

    def setUp(self):
        self.p = h.TempProject()
        self.p.__enter__()
        self.addCleanup(self.p.__exit__, None, None, None)
        root = self.root = self.p.root
        skill = os.path.join(self.p._tmp.name, "SKILL.md")
        with open(skill, "w") as f:
            f.write("skill\n")
        os.makedirs(os.path.join(root, ".flowbook"))
        with open(os.path.join(root, ".flowbook", "config.toml"), "w") as f:
            f.write(CONFIG_TOML.format(skill=skill))
        with open(os.path.join(root, ".gitignore"), "a") as f:
            f.write(".flowbook/\n")
        from flowbook import config
        self.cfg = config.load_config(root)
        m = h.ctx(root, self.cfg, h.MANAGER)
        w = h.ctx(root, self.cfg, h.WORKER)
        h.new_task(m, "T1", self.p.repos)
        h.run_stage(root, self.cfg, "T1", w)
        h.run_stage(root, self.cfg, "T1", w, {"PLAN.md": "p"}, checks={"tests": "pass"})
        self.m = m

    def run_child(self, typed, extra_env=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FLOWBOOK_")}
        env.update(PYTHONPATH=REPO, PYTHONDONTWRITEBYTECODE="1", **(extra_env or {}))
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.root)
            os.execve(sys.executable, [sys.executable, "-m", "flowbook", "human", "approve",
                                       "T1"], env)
        out, deadline, sent = b"", time.time() + 30, False
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.5)
            if r:
                try:
                    chunk = os.read(fd, 1024)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
            m = re.search(rb"Type ([A-Z2-9]{6}) to confirm", out)
            if m and not sent:
                os.write(fd, (typed(m.group(1).decode()) + "\n").encode())
                sent = True
        _, status = os.waitpid(pid, 0)
        os.close(fd)
        return os.waitstatus_to_exitcode(status), out.decode(errors="replace")

    def test_typed_challenge_answers_the_gate(self):
        code, out = self.run_child(lambda c: c)
        self.assertEqual(code, 0, out)
        st = ops.load(self.m, "T1")
        self.assertEqual(st["state"], "ready")
        ev = h.read_events(self.root, "T1")[-1]
        self.assertEqual((ev["type"], ev["channel"], ev["actor"]["kind"]),
                         ("gate.answered", "tty", "human"))

    def test_wrong_text_answers_nothing(self):
        code, out = self.run_child(lambda c: "WRONG1")
        self.assertEqual(code, 2, out)
        self.assertEqual(ops.load(self.m, "T1")["state"], "gate")

    def test_agent_variable_refuses_before_the_challenge(self):
        code, out = self.run_child(lambda c: c, {"FLOWBOOK_AGENT": "1"})
        self.assertEqual(code, 2, out)
        self.assertNotIn("Type ", out)
        self.assertEqual(ops.load(self.m, "T1")["state"], "gate")


if __name__ == "__main__":
    unittest.main()
