"""Every read-only call to Herdr, in one place: `flowbook check --live` (T15) and the watcher (T28).

READ_METHODS is the one list of socket methods a reader may call. Reader.call refuses any other, so
nothing here can send, start, stop or close anything. It uses only public names of the adapter.

- live_view: the neutral view `flowbook.live` reads (ping, session.snapshot, worktree.list, never
  with trust_repository). A snapshot cannot show an agent that has left, so release events come
  from a recorded event file (JSONL, one Herdr event per line, bare or wrapped as
  {"t": ..., "msg": <event>} like the T02 recordings). Exit and crash give the same release event.
- Reader: the watcher's operations: check, agents, read, subscribe.
- SocketStream: one open events.subscribe connection. The adapter makes one connection per call;
  a subscription keeps one open and Herdr writes one JSON line per event to it.

Measured in the T02 spike (Herdr 0.9.0, protocol 22):
- `pane.agent_detected` is global: it arrives for every pane, as `pane_agent_detected`, with
  `released: true` when an agent leaves (exit and crash look the same).
  `pane.agent_status_changed` needs one pane_id each; a pane made later gets no status events.
- A server stop ends the stream with a plain end of file and no event.

A reply of an unexpected shape is an error, never "no agents" (T15 review S3).
"""

import json
import socket
import time

from flowbook.adapters import Unavailable
from flowbook.adapters.herdr import (HerdrBackend, HerdrError, Refused, Unreachable, classify_screen,
                                     error_of)

READ_METHODS = ("ping", "session.snapshot", "worktree.list", "agent.list", "agent.read",
                "events.subscribe")
GLOBAL_TYPE = "pane.agent_detected"
STATUS_TYPE = "pane.agent_status_changed"
REQUEST_ID = "flowbook:events"
CALL_S, CONNECT_S = 30, 10              # the longest wait for one reply; for a subscription
MAX_LINE = 1 << 20                      # one event line is small; more means a broken stream


class Reader:
    """The read operations on one Herdr server. All read-only; see READ_METHODS.

    timeout_s bounds each socket wait. It is set as the transport's own limit, so it also covers
    the version check that the adapter makes before its first call.
    """

    def __init__(self, backend=None):
        self.backend = backend or HerdrBackend()

    def call(self, method, timeout_s=None, **params):
        if method not in READ_METHODS:
            raise Refused("not_a_read", f"{method} is not a read operation; allowed: {READ_METHODS}")
        if timeout_s:
            self.backend.t.timeout_s = timeout_s
        if self.backend.checked is None:
            self.backend.check()
        return self.backend.t.call(method, params)

    def check(self):
        return self.backend.check()

    def agents(self, timeout_s=CALL_S):
        """Every agent the server knows, as adapter views (name, state, pane, seq, ...)."""
        reply = self.call("agent.list", timeout_s)
        rows = reply.get("agents") if isinstance(reply, dict) else None
        if not isinstance(rows, list):
            raise HerdrError("bad_reply", "agent.list: the reply has no list of agents")
        return [HerdrBackend.view(a) for a in rows if isinstance(a, dict)]

    def read(self, name, timeout_s=CALL_S, lines=40):
        """The visible screen, as HerdrBackend.read gives it: name, text, dialog."""
        r = self.call("agent.read", timeout_s, target=name, source="visible", lines=lines)
        r = r.get("read", r) if isinstance(r, dict) else None
        text = r.get("text") if isinstance(r, dict) else 0     # None: no text, as HerdrBackend.read
        if not isinstance(text, (str, type(None))):
            raise HerdrError("bad_reply", "agent.read: the reply is not a screen")
        return {"name": name, "text": text, "dialog": classify_screen(text) if text else None}

    def subscribe(self, panes, timeout_s=CONNECT_S):
        """A stream of agent-detected events (all panes) and status events of these panes."""
        subs = [{"type": GLOBAL_TYPE}] + [{"type": STATUS_TYPE, "pane_id": p} for p in sorted(panes)]
        transport = self.backend.t
        if hasattr(transport, "subscribe"):       # the fake, or a transport with its own streams
            return transport.subscribe(subs, timeout_s)
        return SocketStream(transport.path, subs, timeout_s)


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
            raise error_of(msg["error"])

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


def live_view(repos, events_path=None, backend=None):
    """The neutral view `flowbook.live` reads. `repos`: repo folders to list worktrees for.
    A reply of an unexpected shape is Unavailable: it must never read as "no agents"."""
    reader = Reader(backend)
    try:
        info = reader.check()
        reply = reader.call("session.snapshot")
    except (HerdrError, Refused, OSError) as e:
        raise Unavailable(f"the backend (Herdr) cannot be read: {e}") from None
    except (AttributeError, TypeError, ValueError) as e:     # check() on a malformed ping reply
        raise Unavailable(f"the backend (Herdr) gave a reply of an unexpected shape: {e}") from None
    try:
        snap = _need(_need(reply, dict, "reply").get("snapshot"), dict, "snapshot")
        agents = _rows(snap, "agents", pane_id=str, workspace_id=str, agent_status=str,
                       name=(str, None), cwd=(str, None))
        spaces = _rows(snap, "workspaces", workspace_id=str, worktree=(dict, None))
        workspaces = {w["workspace_id"]: _typed(w.get("worktree") or {}, "workspaces",
                                                checkout_path=(str, None)).get("checkout_path")
                      for w in spaces}
    except ValueError as e:
        raise Unavailable(f"the backend (Herdr) gave a snapshot of an unexpected shape: {e}") from None
    worktrees, errors = {}, {}
    for repo in repos:
        try:
            r = _need(reader.call("worktree.list", cwd=repo), dict, "reply")
            rows = _rows(r, "worktrees", path=str, branch=(str, None), open_workspace_id=(str, None))
        except (HerdrError, OSError, ValueError) as e:
            errors[repo] = str(e)
            continue
        worktrees[repo] = [{"path": w["path"], "branch": w.get("branch"),
                            "workspace": w.get("open_workspace_id")} for w in rows]
    return {
        "backend": f"Herdr {info.get('version')} protocol {info.get('protocol')}",
        "agents": [HerdrBackend.view(a) for a in agents],
        "workspaces": workspaces,
        "worktrees": worktrees,
        "worktree_errors": errors,
        "released": None if events_path is None else released(events_path),
    }


def _need(value, kind, what):
    if not isinstance(value, kind):
        raise ValueError(f"{what} is {type(value).__name__}, not {kind.__name__}")
    return value


def _typed(row, what, **fields):
    """Check the fields Flowbook reads; (type, None) marks one that may be missing or null."""
    for key, kind in fields.items():
        if isinstance(kind, tuple):
            if row.get(key) is None:
                continue
            kind = kind[0]
        _need(row.get(key), kind, f"{what}[].{key}")
    return row


def _rows(reply, key, **fields):
    return [_typed(_need(r, dict, f"{key}[]"), key, **fields)
            for r in _need(reply.get(key), list, key)]


def released(path):
    """The panes whose agent left (exit or crash), from a recorded event file: pane, workspace and
    `at`, the epoch time the recorder wrote (None for a bare event, which has no time). Lines that
    are something else (another event, a reply) are passed over; a broken line is a ValueError."""
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                row = _need(json.loads(line), dict, "the line")
                ev = _need(row.get("msg", row), dict, "the event")
                data = ev.get("data")
                if ev.get("event") != "pane_agent_detected" or not isinstance(data, dict) \
                        or data.get("released") is not True:
                    continue
                _typed(data, "data", pane_id=str, workspace_id=str)
            except ValueError as e:
                raise ValueError(f"{path} line {n} is not a recorded event: {e}") from None
            at = row.get("t")
            out.append({"pane": data["pane_id"], "workspace": data["workspace_id"],
                        "at": at if isinstance(at, (int, float)) else None})
    return out
