"""T14: the Herdr adapter on the fake Herdr server. No Herdr needed.

Covers every operation, G1-10 (trust dialog never accepted), G1-13 (no agent in a pane whose last
agent was killed; screen read before every prompt), the protocol check and the capability dict.
"""

import inspect
import json
import os
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from flowbook.adapters import herdr as H
from flowbook.adapters.herdr_fake import FakeHerdr

import adapter_fixture as F

ROOT = Path(__file__).resolve().parent.parent
REPO = "/scratch/repo"


def backend(**kw):
    fake = FakeHerdr(**kw)
    return H.HerdrBackend(fake), fake


def spawned(name="t14", **kw):
    b, fake = backend()
    info = b.spawn(name, repo_workspace="w0", branch=f"br-{name}", base="main",
                   path=f"{REPO}/wt/{name}", model="haiku", actor="worker:" + name,
                   **F.start(f"{REPO}/wt/{name}"), **kw)
    return b, fake, info


class Check(unittest.TestCase):
    def test_protocol_22_is_tested(self):
        b, _ = backend()
        self.assertEqual(b.check(), {"version": "0.9.0", "protocol": 22, "tested": True})

    def test_newer_protocol_is_accepted_but_not_tested(self):
        b, _ = backend(protocol=23)
        self.assertFalse(b.check()["tested"])

    def test_older_protocol_is_refused(self):
        b, _ = backend(protocol=21)
        with self.assertRaises(H.Refused) as cm:
            b.check()
        self.assertEqual(cm.exception.code, "protocol_too_old")

    def test_first_call_pings_once(self):
        b, fake, _ = spawned()
        b.status("t14")
        self.assertEqual(fake.methods().count("ping"), 1)
        self.assertEqual(fake.methods()[0], "ping")


class Spawn(unittest.TestCase):
    def test_spawn_makes_worktree_new_pane_env_and_model(self):
        b, fake, info = spawned()
        self.assertEqual(info["state"], "idle")
        create = dict(fake.calls)["worktree.create"]
        self.assertEqual((create["branch"], create["base"], create["path"], create["focus"]),
                         ("br-t14", "main", f"{REPO}/wt/t14", False))
        root = "w1:p1"
        self.assertIn(root, fake.panes, "the bare root pane stays, so the workspace stays")
        self.assertIsNone(fake.panes[root]["agent"])
        agent = fake.agents["t14"]
        self.assertNotEqual(agent["pane"], root)
        self.assertEqual(agent["env"]["FLOWBOOK_ACTOR"], "worker:t14")
        self.assertEqual(agent["env"]["FLOWBOOK_AGENT"], "1")
        self.assertEqual(agent["args"][:2], ["--model", "haiku"])
        self.assertEqual(info["pane"], agent["pane"])
        self.assertEqual(info["workspace"], "w1")

    def test_extra_native_args_follow_the_model(self):
        with tempfile.TemporaryDirectory() as d:
            b, fake, _ = spawned(args=["--add-dir", d])
            args = fake.agents["t14"]["args"]
            self.assertEqual(args[:3] + args[4:], ["--model", "haiku", "--settings", "--add-dir", d])

    def test_start_waits_for_the_new_shell(self):
        b, fake = backend()
        b.poll_s = 0
        fake.shell_slow = 3
        info = b.spawn("t1", repo_workspace="w0", branch="b", base="main", path="/p", model="m",
                       actor="worker:t1", **F.start("/p"))
        self.assertEqual(info["state"], "idle")
        self.assertEqual(fake.methods().count("agent.start"), 4)
        starts = {p["pane_id"] for m, p in fake.calls if m == "agent.start"}
        self.assertEqual(starts, {info["pane"]}, "retries stay in the pane made by this call")

    def test_bad_name_is_refused(self):
        b, _ = backend()
        for bad in ("T14", "1abc", "a" * 33, "a b"):
            with self.assertRaises(H.Refused):
                b.spawn(bad, repo_workspace="w0", branch="b", base="main", path="/p", model="m",
                        actor="worker:x", **F.start("/p"))

    def test_live_name_is_refused(self):
        b, fake, _ = spawned()
        with self.assertRaises(H.Refused) as cm:
            b.spawn("t14", workspace="w1", model="haiku", actor="worker:t14",
                    path=f"{REPO}/wt/t14", **F.start(f"{REPO}/wt/t14"))
        self.assertEqual(cm.exception.code, "name_in_use")

    def test_actor_must_be_kind_colon_id(self):
        b, _ = backend()
        with self.assertRaises(H.Refused):
            b.spawn("t1", repo_workspace="w0", branch="b", base="m", path="/p", model="m", actor="t1",
                    **F.start("/p"))


class TrustDialog(unittest.TestCase):
    """G1 decision 10: never accept the folder-trust dialog; report it."""

    def test_trust_dialog_is_refused_and_never_answered(self):
        b, fake = backend(trusted=())
        with self.assertRaises(H.Refused) as cm:
            b.spawn("t1", repo_workspace="w0", branch="b", base="main", path="/new/wt", model="m",
                    actor="worker:t1", **F.start("/new/wt"))
        self.assertEqual(cm.exception.code, "trust_dialog")
        self.assertIn("human", str(cm.exception))
        self.assertNotIn("agent.send_keys", fake.methods())
        self.assertNotIn("agent.prompt", fake.methods())
        self.assertEqual(fake.approved, 0)

    def test_send_and_control_refuse_on_the_trust_dialog(self):
        b, fake = backend(trusted=())
        with self.assertRaises(H.Refused):
            b.spawn("t1", repo_workspace="w0", branch="b", base="main", path="/new/wt", model="m",
                    actor="worker:t1", **F.start("/new/wt"))
        with self.assertRaises(H.Refused):
            b.send("t1", "hello")
        with self.assertRaises(H.Refused):
            b.control("t1", "enter")
        self.assertEqual(fake.approved, 0)


class ScreenBeforePrompt(unittest.TestCase):
    """G1 decision 13: read the screen before every prompt; refuse while a dialog shows."""

    def test_prompt_refused_while_herdr_says_waiting(self):
        b, fake, _ = spawned()
        fake.show_dialog("t14", "permission")
        with self.assertRaises(H.Refused) as cm:
            b.send("t14", "next")
        self.assertEqual(cm.exception.code, "dialog")
        self.assertNotIn("agent.prompt", fake.methods())

    def test_prompt_refused_while_a_dialog_shows_but_herdr_says_idle(self):
        for kind in ("permission", "survey", "trust"):
            b, fake, _ = spawned()
            fake.stale_idle("t14", kind)
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", "next")
            self.assertIn(kind, str(cm.exception))
            self.assertNotIn("agent.prompt", fake.methods())
            self.assertEqual(fake.approved, 0)

    def test_screen_is_read_right_before_each_prompt(self):
        b, fake, _ = spawned()
        b.send("t14", "one")
        b.send("t14", "two")
        m = fake.methods()
        for i, name in enumerate(m):
            if name == "agent.prompt":
                self.assertEqual(m[i - 1], "agent.read")


class KilledPane(unittest.TestCase):
    """G1 decision 13: never start an agent in a pane whose last agent was killed or crashed."""

    def test_no_public_operation_takes_a_pane(self):
        for name, fn in inspect.getmembers(H.HerdrBackend, inspect.isfunction):
            if not name.startswith("_"):
                self.assertNotIn("pane", inspect.signature(fn).parameters, name)

    def test_relaunch_after_a_kill_uses_a_new_pane(self):
        b, fake, info = spawned()
        old = info["pane"]
        fake.kill("t14")
        self.assertEqual(b.status("t14")["state"], "gone")
        again = b.spawn("t14", workspace=info["workspace"], model="haiku", actor="worker:t14",
                        path=info["path"], **F.start(info["path"]))
        self.assertNotEqual(again["pane"], old)
        starts = [p["pane_id"] for m, p in fake.calls if m == "agent.start"]
        self.assertEqual(starts.count(old), 1)
        fake.show_dialog("t14")             # the new pane detects dialogs
        self.assertEqual(b.status("t14")["state"], "agent_waiting_input")

    def test_every_agent_starts_in_a_pane_made_in_the_same_call(self):
        b, fake, info = spawned()
        fake.kill("t14")
        b.spawn("t14", workspace=info["workspace"], model="haiku", actor="worker:t14",
                path=info["path"], **F.start(info["path"]))
        made = []
        for m, p in fake.calls:
            if m in ("pane.split", "workspace.create", "worktree.create"):
                made.append(m)
            if m == "agent.start":
                self.assertEqual(made[-1], "pane.split", "agent.start right after its own pane")
                self.assertFalse(fake.panes[p["pane_id"]].get("killed_before"))
                made.append(m)


class SendControlWaitRead(unittest.TestCase):
    def test_send_returns_turn_end_state(self):
        b, fake, _ = spawned()
        r = b.send("t14", "say hi")
        self.assertEqual(r["state"], "done")
        prompt = dict(fake.calls)["agent.prompt"]
        self.assertEqual(prompt["text"], "say hi")
        self.assertTrue(prompt["wait"]["until"])

    def test_send_to_a_gone_agent_says_gone(self):
        b, fake, _ = spawned()
        fake.kill("t14")
        with self.assertRaises(H.Refused) as cm:
            b.send("t14", "hi")
        self.assertEqual(cm.exception.code, "gone")

    def test_agent_that_dies_mid_turn_is_reported_gone(self):
        b, fake, _ = spawned()
        fake.die_on_next_prompt("t14")
        self.assertEqual(b.send("t14", "work")["state"], "gone")

    def test_hung_agent_times_out_then_ctrl_c_frees_it(self):
        b, fake, _ = spawned()
        fake.hang("t14")
        self.assertEqual(b.status("t14")["state"], "working")
        r = b.wait("t14", ["idle", "done"], timeout_s=1)
        self.assertTrue(r["timed_out"])
        self.assertEqual(r["state"], "working")
        b.control("t14", "ctrl+c")
        self.assertEqual(b.wait("t14", ["idle"], timeout_s=1)["state"], "idle")

    def test_control_keys_are_limited(self):
        b, fake, _ = spawned()
        for key in ("enter", "1", "y", "down", "hello"):
            with self.assertRaises(H.Refused):
                b.control("t14", key)
        self.assertNotIn("agent.send_keys", fake.methods())
        b.control("t14", "escape")
        self.assertEqual(dict(fake.calls)["agent.send_keys"]["keys"], ["escape"])

    def test_wait_maps_agent_waiting_input_to_blocked(self):
        b, fake, _ = spawned()
        fake.show_dialog("t14")
        r = b.wait("t14", ["agent_waiting_input"], timeout_s=1)
        self.assertEqual(r["state"], "agent_waiting_input")
        self.assertEqual([p for m, p in fake.calls if m == "agent.wait"][-1]["until"], ["blocked"])

    def test_wait_refuses_unknown_state(self):
        b, _, _ = spawned()
        with self.assertRaises(H.Refused):
            b.wait("t14", ["blocked"])

    def test_read_returns_text_and_dialog_kind(self):
        b, fake, _ = spawned()
        self.assertIsNone(b.read("t14")["dialog"])
        fake.show_dialog("t14", "survey")
        r = b.read("t14")
        self.assertEqual(r["dialog"], "survey")
        self.assertIn("Enter to select", r["text"])

    def test_status_fields(self):
        b, fake, info = spawned()
        s = b.status("t14")
        self.assertEqual((s["state"], s["pane"], s["workspace"]), ("idle", info["pane"], "w1"))
        self.assertIsInstance(s["seq"], int)


class Classify(unittest.TestCase):
    def test_kinds(self):
        from flowbook.adapters.herdr_fake import SCREENS
        for kind, text in SCREENS.items():
            self.assertEqual(H.classify_screen(text), kind)
        self.assertEqual(H.classify_screen("x\n Enter to confirm · Esc to cancel"), "other")
        self.assertIsNone(H.classify_screen("⏺ done\n\n❯ "))

    def test_footer_match_ignores_case(self):
        """S4: Claude Code 2.1.351 writes the footer in lower case (T14 live)."""
        for footer in ("enter to confirm · esc to cancel", "ENTER TO CONFIRM · ESC TO CANCEL",
                       "Enter to confirm · Esc to cancel"):
            self.assertEqual(H.classify_screen("x\n " + footer), "other", footer)

    def test_numbered_menu_at_the_bottom_is_a_dialog(self):
        """N2: a menu with the cursor on option 1 and no known footer still counts."""
        self.assertEqual(H.classify_screen("How is it going?\n ❯ 1. Good\n   2. Bad"), "other")

    def test_old_dialog_text_far_above_the_bottom_is_ignored(self):
        from flowbook.adapters.herdr_fake import SCREENS
        text = SCREENS["permission"] + "\n" + "\n".join(f"line {i}" for i in range(40)) + "\n❯ "
        self.assertIsNone(H.classify_screen(text))


class Stop(unittest.TestCase):
    def test_stop_exits_checks_gone_and_closes_the_pane(self):
        b, fake, info = spawned()
        r = b.stop("t14")
        self.assertEqual(r, {"stopped": True, "pane": info["pane"]})
        self.assertNotIn(info["pane"], fake.panes)
        m = fake.methods()
        self.assertLess(m.index("agent.prompt"), len(m) - 1 - m[::-1].index("pane.close"))
        self.assertEqual(dict(fake.calls)["agent.prompt"]["text"], "/exit")

    def test_stop_refuses_while_a_dialog_shows(self):
        b, fake, _ = spawned()
        fake.stale_idle("t14")
        with self.assertRaises(H.Refused):
            b.stop("t14")
        self.assertEqual(fake.approved, 0)

    def test_working_agent_gets_no_exit(self):
        """B1: /exit is not queued into a working agent; nothing is killed."""
        b, fake, info = spawned()
        fake.hang("t14")
        with self.assertRaises(H.Refused) as cm:
            b.stop("t14", grace_s=0)
        self.assertEqual(cm.exception.code, "busy")
        self.assertNotIn("agent.prompt", fake.methods())
        self.assertIn(info["pane"], fake.panes)
        self.assertIn("t14", fake.agents)

    def test_agent_that_ignores_exit_is_refused_not_killed(self):
        b, fake, info = spawned()
        fake.ignore_exit("t14")
        with self.assertRaises(H.Refused) as cm:
            b.stop("t14", grace_s=0)
        self.assertEqual(cm.exception.code, "still_running")
        self.assertIn("t14", fake.agents)
        self.assertIn(info["pane"], fake.panes)

    def test_stop_of_a_gone_agent_is_refused_gone(self):
        b, fake, info = spawned()
        fake.kill("t14")
        with self.assertRaises(H.Refused) as cm:
            b.stop("t14")
        self.assertEqual(cm.exception.code, "gone")
        self.assertIn(info["pane"], fake.panes)

    def test_close_pane_closes_the_dead_pane_from_the_spawn_record(self):
        """S5: the pane of an agent that is gone can be closed; it is never reused."""
        b, fake, info = spawned()
        fake.kill("t14")
        r = b.close_pane(info)
        self.assertEqual(r, {"closed": True, "pane": info["pane"]})
        self.assertNotIn(info["pane"], fake.panes)

    def test_close_pane_refuses_while_the_agent_runs(self):
        b, fake, info = spawned()
        with self.assertRaises(H.Refused) as cm:
            b.close_pane(info)
        self.assertEqual(cm.exception.code, "agent_running")
        self.assertIn(info["pane"], fake.panes)

    def test_close_pane_checks_the_record_workspace_and_path(self):
        """R4: a stale or wrong record does not close someone else's bare shell."""
        b, fake, info = spawned()
        fake.kill("t14")
        for wrong in ({"workspace": "w9"}, {"path": "/elsewhere"}):
            with self.assertRaises(H.Refused) as cm:
                b.close_pane(dict(info, **wrong))
            self.assertEqual(cm.exception.code, "not_this_pane", wrong)
        self.assertIn(info["pane"], fake.panes)

    def test_close_pane_refuses_a_pane_with_a_foreground_program(self):
        b, fake, info = spawned()
        fake.kill("t14")
        fake.panes[info["pane"]]["foreground"] = "vim"
        with self.assertRaises(H.Refused) as cm:
            b.close_pane(info)
        self.assertEqual(cm.exception.code, "pane_busy")


class RemoveWorktree(unittest.TestCase):
    def test_clean_worktree_is_removed_branch_kept(self):
        b, fake, info = spawned()
        b.stop("t14")
        r = b.remove_worktree(info["workspace"])
        self.assertEqual(r["path"], f"{REPO}/wt/t14")
        self.assertIn("br-t14", fake.branches)
        self.assertFalse(dict(fake.calls)["worktree.remove"].get("force"))

    def test_workspace_survives_stop_so_remove_finds_it(self):
        b, fake, info = spawned()
        b.stop("t14")
        self.assertIn(info["workspace"], fake.workspaces)
        b.remove_worktree(info["workspace"])
        self.assertNotIn(f"{REPO}/wt/t14", fake.worktrees)

    def test_dirty_worktree_is_refused_with_the_human_command(self):
        b, fake, info = spawned()
        b.stop("t14")
        fake.set_dirty(f"{REPO}/wt/t14")
        with self.assertRaises(H.Refused) as cm:
            b.remove_worktree(info["workspace"])
        self.assertEqual(cm.exception.code, "dirty_worktree")
        self.assertIn(f"herdr worktree remove --workspace {info['workspace']} --force", str(cm.exception))
        self.assertIn(f"{REPO}/wt/t14", fake.worktrees)

    def test_remove_has_no_force_option(self):
        self.assertNotIn("force", inspect.signature(H.HerdrBackend.remove_worktree).parameters)


class Steer(unittest.TestCase):
    def test_messages_are_numbered_and_the_doorbell_names_the_file(self):
        b, fake, _ = spawned()
        with tempfile.TemporaryDirectory() as d:
            inbox = H.inbox_dir(d, "T14")
            self.assertEqual(inbox, os.path.join(d, ".flowbook", "staging", "T14", "inbox"))
            r1 = b.steer("t14", "USER: use plan B", d, "T14")
            r2 = b.steer("t14", "USER: and test it", d, "T14")
            self.assertEqual((r1["n"], r2["n"]), (1, 2))
            self.assertTrue(r1["rung"])
            self.assertEqual(Path(r1["path"]).read_text(), "USER: use plan B\n")
            prompts = [p["text"] for m, p in fake.calls if m == "agent.prompt"]
            self.assertEqual(prompts[-1], H.DOORBELL.format(path=r2["path"]))
            self.assertEqual(len(prompts[-1].splitlines()), 1)

    def test_message_is_kept_unrung_while_a_dialog_shows(self):
        b, fake, _ = spawned()
        fake.stale_idle("t14")
        with tempfile.TemporaryDirectory() as d:
            r = b.steer("t14", "USER: wait", d, "T14")
            self.assertFalse(r["rung"])
            self.assertTrue(r["queued"])
            self.assertIn("dialog", r["reason"])
            self.assertTrue(Path(r["path"]).exists())
        self.assertNotIn("agent.prompt", fake.methods())

    def test_message_is_queued_while_working_then_rung_later(self):
        """B1: no doorbell into a working agent; ring the newest message once it is idle."""
        b, fake, _ = spawned()
        fake.set_state("t14", "working")
        with tempfile.TemporaryDirectory() as d:
            r = b.steer("t14", "USER: later", d, "T14")
            self.assertEqual((r["rung"], r["queued"]), (False, True))
            self.assertIn("busy", r["reason"])
            self.assertNotIn("agent.prompt", fake.methods())
            fake.set_state("t14", "idle")
            again = b.steer("t14", None, d, "T14")
            self.assertEqual((again["n"], again["rung"]), (1, True))
            self.assertEqual([p["text"] for m, p in fake.calls if m == "agent.prompt"],
                             [H.DOORBELL.format(path=r["path"])])

    def test_ring_with_an_empty_inbox_is_refused(self):
        b, _, _ = spawned()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(H.Refused):
                b.steer("t14", None, d, "T14")

    def test_staging_setting_must_stay_inside_the_worktree(self):
        """R2: the staging folder from config is checked too."""
        b, fake, _ = spawned()
        for bad in ("../../../etc", "/etc", "a/../../b", "", "."):
            with self.assertRaises(H.Refused) as cm:
                H.inbox_dir("/wt", "T14", staging=bad)
            self.assertEqual(cm.exception.code, "bad_staging", bad)
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(H.Refused):
                    b.steer("t14", "USER: x", d, "T14", staging=bad)
        self.assertEqual(H.inbox_dir("/wt", "T14", staging="a/b"), "/wt/a/b/T14/inbox")

    def test_task_id_must_not_leave_the_staging_folder(self):
        """N1: the task id is checked before it is used in a path."""
        b, fake, _ = spawned()
        for bad in ("../x", "a/b", "..", "", ".hidden", "a\\b"):
            with self.assertRaises(H.Refused):
                H.inbox_dir("/wt", bad)
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(H.Refused):
                    b.steer("t14", "USER: x", d, bad)
                self.assertEqual(os.listdir(d), [])


class OnlyWhenIdle(unittest.TestCase):
    """B1, S2: text goes only to an agent whose turn has ended (idle or done)."""

    def test_send_refused_while_working_or_unknown(self):
        for state in ("working", "unknown"):
            b, fake, _ = spawned()
            fake.set_state("t14", state)
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", "next")
            self.assertEqual(cm.exception.code, "busy", state)
            self.assertNotIn("agent.prompt", fake.methods())

    def test_send_allowed_after_done(self):
        b, fake, _ = spawned()
        b.send("t14", "one")
        self.assertEqual(b.status("t14")["state"], "done")
        self.assertEqual(b.send("t14", "two")["state"], "done")

    def test_blocked_state_refuses_even_with_no_known_dialog_text(self):
        """S4: Herdr's blocked alone is enough to refuse."""
        b, fake, _ = spawned()
        fake.set_state("t14", "blocked")
        with self.assertRaises(H.Refused) as cm:
            b.send("t14", "next")
        self.assertEqual(cm.exception.code, "dialog")
        self.assertNotIn("agent.prompt", fake.methods())


class ScreenMustBeRead(unittest.TestCase):
    """S1: no text, or blank text, from the screen read means no prompt."""

    def test_missing_or_blank_screen_refuses(self):
        for mode in ("missing", "blank"):
            b, fake, _ = spawned()
            fake.screen_reply = mode
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", "next")
            self.assertEqual(cm.exception.code, "no_screen", mode)
            self.assertNotIn("agent.prompt", fake.methods())


class WaitSeesDeath(unittest.TestCase):
    def test_wait_reports_gone_when_the_agent_died_during_the_wait(self):
        """S3: agent.wait answers done for a dead agent; wait checks, as send does."""
        b, fake, _ = spawned()
        fake.die_on_next_wait("t14")
        self.assertEqual(b.wait("t14", ["idle", "done"], timeout_s=5)["state"], "gone")


class Paths(unittest.TestCase):
    def test_spawn_and_status_return_the_worktree_path(self):
        """S6: records are keyed by agent name plus worktree path."""
        b, fake, info = spawned()
        self.assertEqual(info["path"], f"{REPO}/wt/t14")
        self.assertEqual(b.status("t14")["path"], f"{REPO}/wt/t14")


class Inputs(unittest.TestCase):
    """S7, N3: what reaches the agent's command line and its input box is checked."""

    def spawn(self, **kw):
        b, fake = backend()
        args = dict(repo_workspace="w0", branch="b1", base="main", path="/wt/x", model="haiku",
                    actor="worker:x", **F.start("/wt/x"))
        args.update(kw)
        return b, fake, lambda: b.spawn("x", **args)

    def test_bad_model_is_refused(self):
        for model in ("haiku; touch /tmp/pwn", "a b", "$(x)", "", "-p", "x\n"):
            b, fake, go = self.spawn(model=model)
            with self.assertRaises(H.Refused) as cm:
                go()
            self.assertEqual(cm.exception.code, "bad_model", model)
            self.assertNotIn("worktree.create", fake.methods())

    def test_good_models_pass(self):
        for model in ("haiku", "sonnet", "claude-haiku-5-5", "opus[1m]", "us.anthropic.x:0"):
            _, _, go = self.spawn(model=model)
            self.assertEqual(go()["state"], "idle", model)

    def test_args_outside_the_allow_list_are_refused(self):
        for args in (["--dangerously-skip-permissions"], ["--permission-mode", "bypassPermissions"],
                     ["--permission-mode", "acceptEdits"], ["--permission-mode", "auto"],
                     ["--allowedTools", "Bash"], ["--settings"], ["--settings", "--x"],
                     ["--add-dir", "/a\nb"], ["-p"], ["plain"]):
            b, fake, go = self.spawn(args=args)
            with self.assertRaises(H.Refused) as cm:
                go()
            self.assertEqual(cm.exception.code, "bad_args", args)
            self.assertNotIn("worktree.create", fake.methods())

    def test_allowed_args_pass(self):
        with tempfile.TemporaryDirectory() as d:
            args = ["--add-dir", d, "--session-id",
                    "0b000000-0000-4000-8000-000000000003", "--permission-mode", "default",
                    "--permission-mode", "plan"]
            b, fake, go = self.spawn(args=args)
            go()
            self.assertEqual(fake.agents["x"]["args"][4:], args)

    def test_settings_must_be_an_existing_absolute_file_not_inline_json(self):
        """R1, then M2-10: --settings is no native arg at all (hook settings have their own input,
        tests/test_adapter_hook_settings.py); inline JSON or a file, it is refused."""
        with tempfile.TemporaryDirectory() as d:
            for value in ('{"permissions":{"defaultMode":"bypassPermissions"}}',
                          ' {"permissions":{"allow":["Bash(*)"]}}', "a.json",
                          os.path.join(d, "missing.json"), d):
                _, fake, go = self.spawn(args=["--settings", value])
                with self.assertRaises(H.Refused) as cm:
                    go()
                self.assertEqual(cm.exception.code, "bad_args", value)
                self.assertNotIn("worktree.create", fake.methods())

    def test_add_dir_refuses_root_home_and_relative(self):
        """R3: --add-dir takes an absolute folder, never / or the home folder itself."""
        home = os.path.expanduser("~")
        for value in ("/", "//", home, home + "/", "data", "{x}", "/no/such/folder/here"):
            _, fake, go = self.spawn(args=["--add-dir", value])
            with self.assertRaises(H.Refused) as cm:
                go()
            self.assertEqual(cm.exception.code, "bad_args", value)

    def test_kind_must_be_known(self):
        """R6: only the claude kind is started."""
        for kind in ("bash", "", "claude --x"):
            _, fake, go = self.spawn(kind=kind)
            with self.assertRaises(H.Refused) as cm:
                go()
            self.assertEqual(cm.exception.code, "bad_kind", kind)
            self.assertNotIn("worktree.create", fake.methods())

    def test_line_separators_and_direction_overrides_are_refused(self):
        """R6: characters that can hide or reorder text on screen."""
        b, fake, _ = spawned()
        for ch in ("\u2028", "\u2029", "\u202e", "\u202a", "\u2066", "\u2069", "\u200f",
                   "\u061c"):
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", "a" + ch + "b")
            self.assertEqual(cm.exception.code, "bad_text", repr(ch))
        self.assertNotIn("agent.prompt", fake.methods())

    def test_bad_branch_is_refused(self):
        for branch in ("a;b", "a b", "-x", "a..b", "a\nb"):
            _, fake, go = self.spawn(branch=branch)
            with self.assertRaises(H.Refused):
                go()
            self.assertNotIn("worktree.create", fake.methods())

    def test_control_characters_in_prompt_text_are_refused(self):
        b, fake, _ = spawned()
        for text in ("a\rb", "a\x1b[Ab", "a\x07", "a\x00", "a\x7f", "a\x9bc", "a\x03"):
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", text)
            self.assertEqual(cm.exception.code, "bad_text", repr(text))
        self.assertNotIn("agent.prompt", fake.methods())
        self.assertEqual(b.send("t14", "line one\n\tline two")["state"], "done")

    def test_prompt_text_that_starts_a_shell_command_is_refused(self):
        """HSI review S5: in Claude Code's input box a leading ! runs the rest in bash mode."""
        b, fake, _ = spawned()
        for text in ("!claude --dangerously-skip-permissions", "  !sh -c id", "\n\t!x", "!"):
            with self.assertRaises(H.Refused) as cm:
                b.send("t14", text)
            self.assertEqual(cm.exception.code, "bad_text", repr(text))
        self.assertNotIn("agent.prompt", fake.methods())
        self.assertEqual(b.send("t14", "Read it! Then go on.")["state"], "done")

    def test_spawn_timeout_must_fit_the_schema(self):
        """N3: agent.start accepts more than 3 s and at most 300 s."""
        for t in (3, 301, 600):
            b, fake, go = self.spawn(timeout_s=t)
            with self.assertRaises(H.Refused) as cm:
                go()
            self.assertEqual(cm.exception.code, "bad_timeout", t)
            self.assertNotIn("worktree.create", fake.methods())


class Capabilities(unittest.TestCase):
    def test_every_entry_says_tested_or_not(self):
        self.assertGreaterEqual(len(H.CAPABILITIES), 10)
        for key, entry in H.CAPABILITIES.items():
            self.assertIsInstance(entry["can"], bool, key)
            self.assertIn(entry["tested"], (True, False), key)
            self.assertTrue(entry["note"], key)
        self.assertFalse(H.CAPABILITIES["native_stop"]["can"])
        self.assertTrue(H.CAPABILITIES["model_per_agent"]["can"])

    def test_policy_entries_are_marked_and_events_are_not_offered(self):
        """N5: what Herdr can do is kept apart from what the adapter chooses not to do."""
        for key in ("dirty_worktree_remove", "trust_dialog_auto"):
            self.assertTrue(H.CAPABILITIES[key]["can"], key)
            self.assertIn("policy", H.CAPABILITIES[key], key)
        self.assertIn("T28", H.CAPABILITIES["event_stream"]["note"])
        self.assertIn("no event operation", H.CAPABILITIES["event_stream"]["note"])


class Transport(unittest.TestCase):
    """The real socket transport against a tiny local server: replies, errors, drop, reconnect."""

    def serve(self, path, replies):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(4)
        srv.settimeout(10)

        def run():
            for reply in replies:
                conn, _ = srv.accept()
                with conn, conn.makefile("rwb") as f:
                    req = json.loads(f.readline())
                    if reply is None:
                        continue                    # close without an answer: a dropped socket
                    raw = reply if isinstance(reply, str) else json.dumps({"id": req["id"], **reply})
                    f.write((raw + "\n").encode())
                    f.flush()
            srv.close()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_reply_error_drop_and_reconnect(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            path = os.path.join(d, "s.sock")
            t = self.serve(path, [{"result": {"type": "pong", "protocol": 22}},
                                  {"error": {"code": "agent_not_found", "message": "x"}},
                                  None,
                                  {"result": {"type": "ok"}}])
            tr = H.SocketTransport(path)
            self.assertEqual(tr.call("ping")["protocol"], 22)
            with self.assertRaises(H.HerdrError) as cm:
                tr.call("agent.get", {"target": "x"})
            self.assertEqual(cm.exception.code, "agent_not_found")
            with self.assertRaises(H.Unreachable):
                tr.call("agent.list")
            self.assertEqual(tr.call("agent.list")["type"], "ok")   # next call reconnects
            t.join(5)
            with self.assertRaises(H.Unreachable):
                tr.call("ping")                                       # server gone

    def test_an_error_that_is_not_an_object_is_an_adapter_error(self):
        """T15 review S2: `error` as a plain string gave a traceback."""
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            path = os.path.join(d, "s.sock")
            errors = ["server is busy", ["x"], 5, None]
            t = self.serve(path, [{"error": e} for e in errors])
            tr = H.SocketTransport(path)
            for e in errors:
                with self.subTest(e), self.assertRaises(H.HerdrError) as cm:
                    tr.call("ping")
                self.assertEqual(cm.exception.code, "error")
                self.assertIn(str(e or ""), str(cm.exception))
            t.join(5)

    def test_bad_reply_and_wrong_id_are_adapter_errors(self):
        """N4: a reply that is not JSON, or answers another request, is a clear error."""
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            path = os.path.join(d, "s.sock")
            t = self.serve(path, ["not json", {"id": "other:9", "result": {"type": "ok"}}])
            tr = H.SocketTransport(path)
            with self.assertRaises(H.Unreachable) as cm:
                tr.call("ping")
            self.assertIn("not JSON", str(cm.exception))
            with self.assertRaises(H.Unreachable) as cm:
                tr.call("ping")
            self.assertIn("id", str(cm.exception))
            t.join(5)

    def test_fake_drop_and_restore(self):
        b, fake, _ = spawned()
        fake.drop()
        with self.assertRaises(H.Unreachable):
            b.status("t14")
        fake.restore()
        self.assertEqual(b.status("t14")["state"], "idle")

    def test_server_restart_loses_agents(self):
        b, fake, _ = spawned()
        fake.restart()
        self.assertEqual(b.status("t14")["state"], "gone")

    def test_socket_path_from_session_name(self):
        self.assertTrue(H.socket_path("lab1").endswith("/herdr/sessions/lab1/herdr.sock"))


class OnlyTheAdapterNamesHerdr(unittest.TestCase):
    def test_no_other_module_names_herdr(self):
        allowed = {"flowbook/adapters/herdr.py", "flowbook/adapters/herdr_fake.py",   # guards.py: no
                   "flowbook/adapters/herdr_read.py",                          # T15, T28, HSI
                   "flowbook/adapters/watch.py"}                               # T28
        for path in sorted((ROOT / "flowbook").rglob("*")):
            rel = str(path.relative_to(ROOT))
            if path.is_file() and path.suffix in {".py", ".toml", ".md"} and rel not in allowed:
                self.assertIsNone(re.search(r"herdr", path.read_text(encoding="utf-8"), re.I), rel)

    def test_adapter_within_line_budget(self):
        n = len((ROOT / "flowbook/adapters/herdr.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(n, 400)


if __name__ == "__main__":
    unittest.main()
