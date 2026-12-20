"""Read-only view of a Herdr server for `flowbook check --live` (T15).

It calls only ping, session.snapshot (the CLI's `api snapshot`) and worktree.list, never with
trust_repository. It never sends, starts, stops or closes anything. A snapshot cannot show an agent
that has left, so release events come from a recorded event file (JSONL, one Herdr event per line,
bare or wrapped as {"t": ..., "msg": <event>} like the T02 recordings). Exit and crash give the
same release event (T02 note 7).
"""

import json

from flowbook.adapters import Unavailable
from flowbook.adapters.herdr import HerdrBackend, HerdrError, Refused

READ_METHODS = ("ping", "session.snapshot", "worktree.list")


def live_view(repos, events_path=None, backend=None):
    """The neutral view `flowbook.live` reads. `repos`: repo folders to list worktrees for.
    A reply of an unexpected shape is Unavailable: it must never read as "no agents"."""
    b = backend or HerdrBackend()
    try:
        info = b.check()
        reply = b.t.call("session.snapshot", {})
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
            r = _need(b.t.call("worktree.list", {"cwd": repo}), dict, "reply")
            rows = _rows(r, "worktrees", path=str, branch=(str, None), open_workspace_id=(str, None))
        except (HerdrError, OSError, ValueError) as e:
            errors[repo] = str(e)
            continue
        worktrees[repo] = [{"path": w["path"], "branch": w.get("branch"),
                            "workspace": w.get("open_workspace_id")} for w in rows]
    return {
        "backend": f"Herdr {info.get('version')} protocol {info.get('protocol')}",
        "agents": [HerdrBackend._view(a) for a in agents],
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
