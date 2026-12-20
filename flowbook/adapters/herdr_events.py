"""Herdr reads for the watcher (T28): the agent list and the event stream. Read-only.

The Herdr adapter (herdr.py) makes one connection per call. An event subscription is different: one
connection stays open and Herdr writes one JSON line per event to it. So the stream has its own
small class here, beside the adapter, and herdr.py stays within its line budget.

Measured in the T02 spike (Herdr 0.9.0, protocol 22):
- Subscribe with events.subscribe. `pane.agent_detected` is global: it arrives for every pane, as
  `pane_agent_detected`, with `released: true` when an agent leaves (exit and crash look the same).
  `pane.agent_status_changed` needs one pane_id each; a pane made later gets no status events.
- A server stop ends the stream with a plain end of file and no event.

Nothing here writes to a pane: no prompt, no key, no close. The watcher uses only these operations.
"""

import json
import socket
import time

from flowbook.adapters.herdr import HerdrBackend, HerdrError, Unreachable

GLOBAL_TYPE = "pane.agent_detected"
STATUS_TYPE = "pane.agent_status_changed"
REQUEST_ID = "flowbook:events"
CALL_S, CONNECT_S = 30, 10              # the longest wait for one reply; for a subscription
MAX_LINE = 1 << 20                      # one event line is small; more means a broken stream


class SocketStream:
    """One open events.subscribe connection. next() gives one event, or None when time runs out."""

    def __init__(self, path, subscriptions, connect_s=CONNECT_S):
        self.buf = b""
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        req = {"id": REQUEST_ID, "method": "events.subscribe",
               "params": {"subscriptions": subscriptions}}
        try:
            self.sock.settimeout(connect_s)
            self.sock.connect(path)
            self.sock.sendall((json.dumps(req) + "\n").encode())
            deadline = time.monotonic() + connect_s
            while True:                 # events may come before the reply; the poll covers them
                msg = self.next(deadline - time.monotonic())
                if msg is None:
                    raise Unreachable("events.subscribe: no reply")
                if msg.get("id") == REQUEST_ID:
                    break
        except OSError as e:
            self.close()
            raise Unreachable(f"events.subscribe: {e}") from None
        except HerdrError:
            self.close()
            raise
        if "error" in msg:
            self.close()
            err = msg["error"] or {}
            raise HerdrError(err.get("code", "error"), err.get("message", ""))

    def next(self, timeout_s):
        """The next message as a dict; None if none came in time; Unreachable at end of stream."""
        deadline = time.monotonic() + max(timeout_s, 0)
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            except OSError as e:
                raise Unreachable(f"event stream: {e}") from None
            if not chunk:
                raise Unreachable("event stream ended (the server stopped or dropped it)")
            self.buf += chunk
            if len(self.buf) > MAX_LINE and b"\n" not in self.buf:
                raise Unreachable("event stream: a line is too long")
        line, _, self.buf = self.buf.partition(b"\n")
        try:
            msg = json.loads(line)
        except ValueError:
            raise Unreachable(f"event stream: a line is not JSON: {line[:80]!r}") from None
        return msg if isinstance(msg, dict) else {}

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class HerdrEvents:
    """The watcher's operations on Herdr: check, agents, read, subscribe. All read-only.

    timeout_s bounds each socket wait. It is set as the transport's own limit, so it also covers
    the version check that the adapter makes before its first call.
    """

    def __init__(self, backend):
        self.backend = backend

    def check(self):
        return self.backend.check()

    def agents(self, timeout_s=CALL_S):
        """Every agent the server knows, as adapter views (name, state, pane, seq, ...)."""
        self.backend.t.timeout_s = timeout_s
        reply = self.backend._call("agent.list")
        return [HerdrBackend._view(a) for a in reply.get("agents") or [] if isinstance(a, dict)]

    def read(self, name, timeout_s=CALL_S):
        self.backend.t.timeout_s = timeout_s
        return self.backend.read(name)

    def subscribe(self, panes, timeout_s=CONNECT_S):
        """A stream of agent-detected events (all panes) and status events of these panes."""
        subs = [{"type": GLOBAL_TYPE}] + [{"type": STATUS_TYPE, "pane_id": p} for p in sorted(panes)]
        transport = self.backend.t
        if hasattr(transport, "subscribe"):       # the fake, or a transport with its own streams
            return transport.subscribe(subs, timeout_s)
        return SocketStream(transport.path, subs, timeout_s)
