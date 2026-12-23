"""HSI AC2 to AC4: the one Herdr read module, its error replies, and the auto-mode popup.

AC2: a string `error` on the event subscription is a HerdrError, not a traceback; a reply with no
`agents` list is an error, never "no agents". AC3: herdr_read.py holds every read call, with one
list of allowed methods and public names only. AC4: the "Teach auto mode" popup recorded in T13
(evidence/T13/live/run-4.log, the manager's screen) is a named dialog.
"""

import ast
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from flowbook import live
from flowbook.adapters import guards as G
from flowbook.adapters import herdr as H
from flowbook.adapters import herdr_read as R
from flowbook.adapters import watch as W
from flowbook.adapters.herdr_fake import FakeHerdr

import adapter_fixture as F

ROOT = Path(__file__).resolve().parent.parent
POPUP = (ROOT / "tests/fixtures/screens/t13-teach-auto-mode.txt").read_text(encoding="utf-8")
# Claude Code's newer folder-trust question, recorded in the HSI round 3 live check (paths masked)
TRUST_REPO = (ROOT / "tests/fixtures/screens/hsi-trust-repository.txt").read_text(encoding="utf-8")


def serve(reply):
    """A one-shot Unix socket server that answers the subscription with `reply`."""
    path = os.path.join(tempfile.mkdtemp(), "s.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)
    srv.settimeout(5)

    def run():
        try:
            conn, _ = srv.accept()
        except OSError:
            return
        with conn:
            req = json.loads(conn.makefile("rb").readline())
            conn.sendall((json.dumps(dict(reply, id=req["id"])) + "\n").encode())
        srv.close()
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return path, th


class ErrorReplies(unittest.TestCase):
    def test_a_string_error_on_subscribe_is_a_herdr_error(self):
        for error, code, message in (("boom", "error", "boom"), (None, "error", ""),
                                     ({"code": "bad", "message": "x"}, "bad", "x"),
                                     (7, "error", "7")):
            with self.subTest(error=error):
                path, th = serve({"error": error})
                with self.assertRaises(H.HerdrError) as cm:
                    R.SocketStream(path, [])
                th.join(5)
                self.assertEqual((cm.exception.code, str(cm.exception)), (code, f"{code}: {message}"))

    def test_the_transport_reads_errors_the_same_way(self):
        for error in ("boom", None, 7, {"code": "bad", "message": "x"}):
            e = H.error_of(error)
            self.assertIsInstance(e, H.HerdrError)

    def test_a_reply_with_no_agents_list_is_an_error(self):
        for reply in ({"type": "agent_list"}, {"agents": None}, {"agents": "x"}, {"agents": {}}):
            with self.subTest(reply=reply):
                fake = FakeHerdr()
                fake.m_agent_list = lambda reply=reply: reply
                with self.assertRaises(H.HerdrError) as cm:
                    R.Reader(H.HerdrBackend(fake)).agents()
                self.assertEqual(cm.exception.code, "bad_reply")      # N4: not "unreachable"

    def test_an_empty_list_is_no_agents(self):
        fake = FakeHerdr()
        self.assertEqual(R.Reader(H.HerdrBackend(fake)).agents(), [])

    def test_a_read_reply_of_the_wrong_shape_is_a_clear_error(self):
        """N3: no AttributeError; the watcher reads such a screen as unknown."""
        for reply in ([], {"read": "x"}, "x", {"read": {"text": 7}}, None):
            with self.subTest(reply=reply):
                fake = FakeHerdr()
                fake.m_agent_read = lambda reply=reply, **kw: reply
                reader = R.Reader(H.HerdrBackend(fake))
                with self.assertRaises(H.HerdrError) as cm:
                    reader.read("f1")
                self.assertEqual(cm.exception.code, "bad_reply")
                self.assertEqual(W.Watcher(reader, agents={"f1": "w1:p1"}).screen("f1"), "unknown")

    def test_the_watcher_does_not_call_a_bad_reply_a_crash(self):
        fake = FakeHerdr()
        ws, pane = fake._new_ws("/r/f1")
        fake.m_agent_start("f1", "claude", pane)
        fake.m_agent_list = lambda: {"type": "agent_list"}
        w = W.Watcher(R.Reader(H.HerdrBackend(fake)), agents={"f1": pane})
        with self.assertRaises(H.HerdrError):
            w.poll()                    # run() retries it, and after --down-s says "unreachable"


class OneReadModule(unittest.TestCase):
    def test_the_old_modules_are_gone(self):
        for name in ("herdr_view.py", "herdr_events.py"):
            self.assertFalse((ROOT / "flowbook/adapters" / name).exists(), name)

    def test_one_list_of_read_methods(self):
        self.assertEqual(set(R.READ_METHODS), {"ping", "session.snapshot", "worktree.list",
                                               "agent.list", "agent.read", "events.subscribe"})

    def test_a_method_outside_the_list_is_refused_before_any_call(self):
        fake = FakeHerdr()
        r = R.Reader(H.HerdrBackend(fake))
        for method in ("agent.prompt", "agent.send_keys", "pane.close", "worktree.remove"):
            with self.assertRaises(H.Refused):
                r.call(method)
        self.assertEqual(fake.calls, [])

    def test_every_operation_calls_only_listed_methods(self):
        fake = FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        b.spawn("f1", repo_workspace="w0", branch="b", base="main", path="/r/wt", model="haiku",
                actor="worker:f1", **F.start("/r/wt"))
        n = len(fake.calls)
        r = R.Reader(b)
        r.check()
        r.agents()
        r.read("f1")
        r.subscribe({"w1:p2"})
        R.live_view(["/r"], backend=b)
        self.assertLessEqual(set(fake.methods()[n:]), set(R.READ_METHODS))

    def test_no_private_names_of_the_adapter_outside_it(self):
        for path in sorted((ROOT / "flowbook").rglob("*.py")):
            if path.name in ("herdr.py", "herdr_fake.py"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertEqual(used & {"_call", "_view", "_guard", "_start", "_ready"}, set(),
                             str(path.relative_to(ROOT)))

    def test_live_and_watch_use_it(self):
        self.assertIs(live.find_view(), R.live_view)
        self.assertIs(W.Reader, R.Reader)

    def test_read_gives_the_screen_and_its_dialog(self):
        fake = FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        b.spawn("f1", repo_workspace="w0", branch="b", base="main", path="/r/wt", model="haiku",
                actor="worker:f1", **F.start("/r/wt"))
        fake.show_dialog("f1", "permission")
        self.assertEqual(R.Reader(b).read("f1"), b.read("f1"))


class TrustRepository(unittest.TestCase):
    """HSI live check, round 3: "Trust this repository?" is the trust dialog, never "other", so
    spawn refuses with trust_dialog and a human answers it."""

    def test_it_is_the_trust_dialog(self):
        for screen in (TRUST_REPO, TRUST_REPO.upper(), TRUST_REPO.lower()):
            self.assertEqual(G.classify_screen(screen), "trust")
            self.assertEqual(W.classify(screen), "trust")

    def test_spawn_refuses_with_trust_dialog(self):
        from unittest import mock
        from flowbook.adapters import herdr_fake
        fake = FakeHerdr(trusted=())
        b = H.HerdrBackend(fake, poll_s=0)
        with self.assertRaises(H.Refused) as cm, mock.patch.dict(herdr_fake.SCREENS, trust=TRUST_REPO):
            b.spawn("f1", repo_workspace="w0", branch="b", base="main", path="/r/wt", model="haiku",
                    actor="worker:f1", **F.start("/r/wt"))
        self.assertEqual(cm.exception.code, "trust_dialog")
        self.assertEqual(fake.approved, 0)


class AutoModePopup(unittest.TestCase):
    """T13 F7: recorded on the manager's screen, between turns, after a refused tool call."""

    def test_it_is_a_named_dialog(self):
        self.assertEqual(G.classify_screen(POPUP), "auto_mode")
        self.assertEqual(W.classify(POPUP), "auto_mode")
        self.assertIn("auto_mode", W.DIALOGS)
        self.assertIn("auto_mode", W.CLASSES)

    def test_case_is_ignored(self):
        """N2: Claude Code changes the case of its marks between versions (T14)."""
        for screen in (POPUP.upper(), POPUP.lower()):
            self.assertEqual(G.classify_screen(screen), "auto_mode")
            self.assertEqual(W.classify(screen), "auto_mode")

    def spawned(self):
        fake = FakeHerdr()
        b = H.HerdrBackend(fake, poll_s=0)
        b.spawn("f1", repo_workspace="w0", branch="b", base="main", path="/r/wt", model="haiku",
                actor="worker:f1", **F.start("/r/wt"))
        fake._set("f1", "idle", POPUP)          # Herdr says idle: the popup comes between turns
        return b, fake

    def test_send_is_refused_while_it_shows(self):
        b, fake = self.spawned()
        with self.assertRaises(H.Refused) as cm:
            b.send("f1", "hello")
        self.assertEqual(cm.exception.code, "dialog")
        self.assertIn("auto_mode", str(cm.exception))
        self.assertEqual(fake.approved, 0)
        self.assertNotIn("agent.prompt", fake.methods())

    def test_the_watcher_wakes_with_a_question(self):
        b, fake = self.spawned()
        out = W.Watcher(R.Reader(b), agents={"f1": fake.agents["f1"]["pane"]}).poll()
        self.assertEqual((out["reason"], out["screen"]), ("question", "auto_mode"))
        self.assertIn("auto_mode", out["next"])

    def test_the_seen_mark_accepts_it(self):
        a = W.parser().parse_args(["--seen", "f1:3:auto_mode:w1:p2"])
        self.assertEqual(a.seen, [("f1", (3, "auto_mode", "w1:p2"))])


if __name__ == "__main__":
    unittest.main()
