"""T28: the watcher against a live Herdr, in its own named scratch session only.

Skipped unless HERDR_ENV is set, FLOWBOOK_LIVE_HERDR=1 and FLOWBOOK_LIVE_CLAUDE=1 (it starts one
haiku Claude and sends it one short prompt). The server is `fbt28-<random>`, started with a clean
environment and stopped and deleted at the end, as in tests/test_adapter_herdr_live.py. The default
session is never called. The test fixture accepts the folder-trust dialog once, for its own scratch
repo only (decision M2-5). FLOWBOOK_LIVE_RECORD=<file> keeps a JSON record.
"""

import os
import secrets
import sys
import tempfile
import threading
import unittest

from flowbook.adapters import herdr as H
from flowbook.adapters import herdr_read as E
from flowbook.adapters import watch as W

sys.path.insert(0, os.path.dirname(__file__))

import test_adapter_herdr_live as L  # noqa: E402

PREFIX = "fbt28-"


@unittest.skipUnless(L.CLAUDE, "live watcher cases need HERDR_ENV, FLOWBOOK_LIVE_HERDR=1 and "
                               "FLOWBOOK_LIVE_CLAUDE=1")
class LiveWatch(L.Lab):
    """Ordered steps. One agent, haiku. The watcher runs in a thread with a hard time limit."""

    record = []

    @classmethod
    def setUpClass(cls):
        cls.session = PREFIX + secrets.token_hex(3)
        assert cls.session != "default"
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix=PREFIX))
        cls.sock = H.socket_path(cls.session)
        cls.start_server()
        try:
            cls.setup_lab()
            path = os.path.join(cls.root, "wt", "w")
            try:
                cls.b.spawn("fw", repo_workspace=cls.ws, branch=PREFIX + "w", base="main",
                            path=path, model="haiku", actor="worker:fw",
                            args=["--permission-mode", "default"], **cls.hooks(path))
            except H.Refused as e:
                if e.code != "trust_dialog":
                    raise
                cls.t.call("agent.send_keys", {"target": "fw", "keys": ["down", "enter"]})
            cls.b.wait("fw", ["idle", "done"], timeout_s=60)
        except BaseException:
            cls.stop_server()
            raise

    def watch(self, **kw):
        """Run the watcher in a thread; return (thread, result holder)."""
        ops = E.Reader(H.HerdrBackend(H.SocketTransport(self.sock)))
        out = {}
        w = W.Watcher(ops, prefixes=("fw",), poll_s=5, down_s=30, **kw)
        th = threading.Thread(target=lambda: out.update(w.run()), daemon=True)
        th.start()
        return th, out

    def test_1_turn_end_at_a_gate(self):
        th, out = self.watch(idle_s=150, max_s=180)
        r = self.b.send("fw", "Reply with exactly this one line and nothing else: STATUS: waiting",
                        timeout_s=120)
        th.join(200)
        screen = self.b.read("fw")["text"]
        self.rec("turn_end_gate", send_state=r["state"], watch=out, screen_class=W.classify(screen),
                 tail=[ln for ln in screen.splitlines() if ln.strip()][-8:])
        self.assertFalse(th.is_alive())
        self.assertEqual((out["reason"], out["agent"], out["screen"]), ("gate", "fw", "gate"))

    def test_2_turn_end_plain_idle(self):
        r = self.b.send("fw", "Reply with the single word PONG and nothing else.", timeout_s=120)
        th, out = self.watch(idle_s=10, max_s=150)     # after the send: the gate screen is gone
        th.join(180)
        screen = self.b.read("fw")["text"]
        self.rec("turn_end_idle", send_state=r["state"], watch=out, screen_class=W.classify(screen))
        self.assertFalse(th.is_alive())
        self.assertEqual((out["reason"], out["agent"]), ("idle", "fw"))
        self.assertGreaterEqual(out["waited_s"], 10)

    def test_3_agent_gone(self):
        th, out = self.watch(idle_s=300, max_s=120)
        stopped = self.b.stop("fw")                    # /exit, no model call; closes the pane
        th.join(150)
        self.rec("agent_gone", stop=stopped, watch=out)
        self.assertFalse(th.is_alive())
        self.assertEqual((out["reason"], out["agent"], out["state"]), ("crash", "fw", "gone"))


if __name__ == "__main__":
    unittest.main()
