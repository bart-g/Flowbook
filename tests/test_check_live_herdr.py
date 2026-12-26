"""T15: the read-only live view against a real Herdr, in its own named scratch session only.

Skipped unless HERDR_ENV is set and FLOWBOOK_LIVE_HERDR=1, like the T14 live tests. No agent is
started, so it spends no model quota. The class starts its own server `fbt15-<random>` with a clean
environment, works in a scratch repo under a fresh temp folder, and stops and deletes its session
at the end. It never calls the default session.
"""

import os
import secrets
import subprocess
import tempfile
import time
import unittest

from test_adapter_herdr_live import CLEAN_ENV, LIVE, git

from flowbook.adapters import herdr as H
from flowbook.adapters import herdr_read

PREFIX = "fbt15-"


@unittest.skipUnless(LIVE, "live Herdr cases need HERDR_ENV and FLOWBOOK_LIVE_HERDR=1")
class LiveView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = PREFIX + secrets.token_hex(3)
        assert cls.session != "default"
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix=PREFIX))
        cls.sock = H.socket_path(cls.session)
        cls.start_server()
        try:
            cls.t = H.SocketTransport(cls.sock)
            cls.repo = os.path.join(cls.root, "repo")
            os.makedirs(cls.repo)
            git("init", "-q", "-b", "main", cwd=cls.repo)
            git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                "--allow-empty", "-m", "init", cwd=cls.repo)
            ws = cls.t.call("workspace.create", {"cwd": cls.repo, "label": PREFIX + "main",
                                                 "focus": False})["workspace"]["workspace_id"]
            cls.wt = os.path.join(cls.root, "wt1")
            r = cls.t.call("worktree.create", {"workspace_id": ws, "branch": PREFIX + "b1",
                                               "base": "main", "path": cls.wt,
                                               "label": PREFIX + "wt1", "focus": False})
            cls.wt_ws = r["workspace"]["workspace_id"]
        except BaseException:
            cls.stop_server()
            raise

    @classmethod
    def start_server(cls):
        with open(os.path.join(cls.root, "server.log"), "a") as log:
            cls.server = subprocess.Popen(["herdr", "--session", cls.session, "server"],
                                          env=CLEAN_ENV, stdout=log, stderr=subprocess.STDOUT,
                                          start_new_session=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if os.path.exists(cls.sock):
                try:
                    H.SocketTransport(cls.sock, timeout_s=5).call("ping")
                    return
                except H.HerdrError:
                    pass
            time.sleep(0.2)
        cls.stop_server()
        raise RuntimeError("scratch Herdr server did not start")

    @classmethod
    def herdr_session(cls, verb):
        subprocess.run(["herdr", "session", verb, cls.session, "--json"], env=CLEAN_ENV,
                       capture_output=True, timeout=30)

    @classmethod
    def stop_server(cls):
        cls.herdr_session("stop")
        try:
            cls.server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            cls.server.kill()                  # only the server process this class started
            cls.server.wait(timeout=10)
        cls.herdr_session("delete")

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()

    def view(self):
        return herdr_read.live_view([self.repo], backend=H.HerdrBackend(self.t))

    def test_view_shapes_and_restart(self):
        v = self.view()
        self.assertEqual([], v["agents"])
        self.assertEqual({}, v["worktree_errors"])
        trees = {os.path.realpath(w["path"]): w for w in v["worktrees"][self.repo]}
        self.assertEqual(self.wt_ws, trees[os.path.realpath(self.wt)]["workspace"])
        self.assertEqual(os.path.realpath(self.wt), os.path.realpath(v["workspaces"][self.wt_ws]))
        self.herdr_session("stop")
        self.server.wait(timeout=30)
        type(self).start_server()
        after = self.view()        # layout and ids survive a server restart (T02)
        self.assertEqual(v["workspaces"], after["workspaces"])
        self.assertEqual(v["worktrees"], after["worktrees"])


if __name__ == "__main__":
    unittest.main()
