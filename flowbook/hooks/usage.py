"""Usage and lifecycle hooks (T29): they write the usage side file of a task (spec §2.4).

Not enforcement. They fail open and silent: any error writes nothing and blocks nothing.

The side file is `<records>/usage/<task>.jsonl`. One JSON object per line, each with `ts` (UTC,
seconds, `Z`), `task`, `session`, `kind` and `actor` (FLOWBOOK_ACTOR, or null). Each line is one
`os.write` on a file opened with `O_APPEND`. No records lock, no hash chain, no commit (the records
repo ignores `usage/`); nothing folds it and no guard reads it. Numbers, ids and short enum words
only, never prompt or output text. A torn last line is skipped by readers.

| kind | written by | fields |
|---|---|---|
| `session` | SessionStart | `source` (startup, resume, clear, compact), `model` |
| `usage` | the status line, when a value changed | `ctx_pct`, `ctx_tokens`, `window`, `cost_usd`, `model`, `billing` |
| `compact` | PreCompact | `trigger` |
| `peak` | PreCompact, SessionEnd (from the session log) | `peak_tokens`, `compactions` |
| `busy` | UserPromptSubmit, Stop, StopFailure, SessionEnd | `state` (busy, idle, ended), `source`, `error`, `reason` |
"""

import datetime
import json
import os
import re

SIDE_DIR = "usage"
EVENTS = ("status", "session-start", "pre-compact", "prompt", "stop-failure", "session-end")
TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
MAX_STDIN = 1 << 20
TAIL_BYTES = 64 << 10           # how far back the status line looks for its last line
LOG_BYTES = 16 << 20            # how much of a session log the peak scan reads (the end of it)


# ------------------------------------------------------------------------------ the side file

def side_path(records, task):
    if not TASK_RE.fullmatch(task or "") or ".." in task:
        raise ValueError(f"bad task id {task!r}")
    return os.path.join(records, SIDE_DIR, f"{task}.jsonl")


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _word(v, n=32):
    """A short enum word from a hook input, or None: never free text."""
    if not isinstance(v, str):
        return None
    return re.sub(r"[^a-z0-9_]", "", v.lower().replace("-", "_"))[:n] or None


def _id(v):
    return v if isinstance(v, str) and ID_RE.fullmatch(v) else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def append(records, task, rec, env=None):
    """Append one line. The records folder must exist already; `usage/` is made if missing."""
    path = side_path(records, task)
    if not os.path.isdir(records):
        raise FileNotFoundError(records)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    actor = (env or {}).get("FLOWBOOK_ACTOR")
    line = {"ts": _now(), "task": task, "actor": (_id(actor) or "invalid") if actor else None}
    line.update(rec)
    data = (json.dumps(line, sort_keys=True, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                 0o600)
    try:
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            data = b"\n" + data        # after a torn line: start a new one, keep this one whole
        os.write(fd, data)
    finally:
        os.close(fd)


def _parse(lines):
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue                                 # a torn line
        if isinstance(rec, dict):
            out.append(rec)
    return out


def read(records, task):
    try:
        with open(side_path(records, task), "rb") as f:
            return _parse(f.read().decode("utf-8", "replace").splitlines())
    except FileNotFoundError:
        return []


def _tail(records, task):
    try:
        with open(side_path(records, task), "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return []
    return _parse(lines[1:] if size > TAIL_BYTES else lines)


# ------------------------------------------------------------------------------ the inputs

def _billing(event, env):
    if isinstance(event.get("rate_limits"), dict):
        return "subscription"
    if (env or {}).get("ANTHROPIC_API_KEY"):
        return "api"
    return "unknown"


def status_numbers(event, env=None):
    cw = event.get("context_window") if isinstance(event.get("context_window"), dict) else {}
    cu = cw.get("current_usage") if isinstance(cw.get("current_usage"), dict) else None
    tokens = None
    if cu is not None:
        parts = [_num(cu.get(k)) for k in ("input_tokens", "cache_read_input_tokens",
                                           "cache_creation_input_tokens")]
        tokens = sum(p for p in parts if p is not None) if any(p is not None for p in parts) \
            else None
    cost = event.get("cost") if isinstance(event.get("cost"), dict) else {}
    model = event.get("model") if isinstance(event.get("model"), dict) else {}
    return {"ctx_pct": _num(cw.get("used_percentage")), "ctx_tokens": tokens,
            "window": _num(cw.get("context_window_size")),
            "cost_usd": _num(cost.get("total_cost_usd")), "model": _id(model.get("id")),
            "billing": _billing(event, env)}


def status_text(task, n):
    pct = "?" if n["ctx_pct"] is None else f"{n['ctx_pct']:g}%"
    cost = "" if n["cost_usd"] is None else f" · ${n['cost_usd']:.2f}"
    return f"flowbook {task or '?'} · ctx {pct}{cost}"


def transcript_peak(path):
    """(peak context tokens, compaction count) from a Claude Code session log (T02 F8)."""
    peak, compactions = None, 0
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - LOG_BYTES))
        if size > LOG_BYTES:
            f.readline()
        for raw in f:
            if b'"usage"' not in raw and b"compact_boundary" not in raw:
                continue
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("type") == "system" and e.get("subtype") == "compact_boundary":
                compactions += 1
            msg = e.get("message") if isinstance(e.get("message"), dict) else {}
            u = msg.get("usage") if e.get("type") == "assistant" else None
            if isinstance(u, dict):
                n = sum(_num(u.get(k)) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                      "cache_creation_input_tokens"))
                peak = n if peak is None else max(peak, n)
    return peak, compactions


# ------------------------------------------------------------------------------ the hooks

def _peak_line(event):
    path = event.get("transcript_path")
    if not isinstance(path, str) or not path:
        return None
    try:
        peak, compactions = transcript_peak(path)
    except Exception:              # noqa: BLE001 - fail open
        return None
    return {"kind": "peak", "peak_tokens": peak, "compactions": compactions}


def handle(name, event, task, records, env=None):
    """Write the lines for one hook input. Returns the text to print (status line only)."""
    session = _id(event.get("session_id"))
    lines, text = [], None
    if name == "status":
        n = status_numbers(event, env)
        text = status_text(task, n)
        last = next((r for r in reversed(_tail(records, task))
                     if r.get("kind") == "usage" and r.get("session") == session), None)
        if last is None or any(last.get(k) != v for k, v in n.items()):
            lines.append(dict(kind="usage", **n))
    elif name == "session-start":
        model = event.get("model")
        lines.append({"kind": "session", "source": _word(event.get("source")),
                      "model": _id(model if isinstance(model, str) else None)})
    elif name == "pre-compact":
        lines.append({"kind": "compact", "trigger": _word(event.get("trigger"))})
        lines.append(_peak_line)
    elif name == "prompt":
        lines.append({"kind": "busy", "state": "busy", "source": "UserPromptSubmit"})
    elif name == "stop":
        lines.append({"kind": "busy", "state": "idle", "source": "Stop"})
    elif name == "stop-failure":
        lines.append({"kind": "busy", "state": "idle", "source": "StopFailure",
                      "error": _word(event.get("error"))})
    elif name == "session-end":
        lines.append({"kind": "busy", "state": "ended", "source": "SessionEnd",
                      "reason": _word(event.get("reason"))})
        lines.append(_peak_line)
    else:
        raise ValueError(f"unknown usage event {name!r}")
    for rec in lines:              # the log scan runs last, after the cheap lines are written
        rec = rec(event) if callable(rec) else rec
        if rec is not None:
            append(records, task, dict(rec, session=session), env)
    return text


def _opts(argv):
    """`--task <id> --records <dir>` from a hook command line; anything else is an error."""
    out, it = {}, iter(argv)
    for word in it:
        if word not in ("--task", "--records"):
            raise ValueError(f"unknown argument {word!r}")
        out[word[2:]] = next(it)
    if not os.path.isabs(out.get("records", "")):
        raise ValueError("--records must be an absolute path")
    return out.get("task"), out["records"]


def record_stop(argv, event, env=None):
    """The busy part of the shared Stop hook (entry.py calls it after H4 let the turn end)."""
    if not argv:
        return
    task, records = _opts(argv)
    handle("stop", event, task, records, env)


def main(argv, stdin, stdout, env=None):
    """Run one usage hook. Always exit 0; print nothing but the status line."""
    env = os.environ if env is None else env
    name = argv[0] if argv else None
    text = None
    try:
        task, records = _opts(argv[1:])
        if name == "status":
            text = status_text(task, status_numbers({}))
        event = json.loads(stdin.read(MAX_STDIN))
        if not isinstance(event, dict) or name not in EVENTS:
            raise ValueError("bad hook input")
        if name == "status":
            text = status_text(task, status_numbers(event, env))
        handle(name, event, task, records, env)
    except Exception:              # noqa: BLE001 - fail open and silent (AC5)
        pass
    if name == "status":
        stdout.write((text or "flowbook") + "\n")
    return 0


# ------------------------------------------------------------------------------ the reader

def _blank():
    return {"ctx_pct": None, "ctx_tokens": None, "window": None, "peak_tokens": None,
            "peak_pct": None, "compactions": 0, "cost_usd": None, "billing": "unknown",
            "model": None, "busy": None, "first": None, "last": None}


def summary(records, task):
    """Per session id and per task: the numbers `wf score` needs. Unknown values are None."""
    sessions = {}
    for r in read(records, task):
        sid = r.get("session")
        if not isinstance(sid, str):
            continue
        s = sessions.setdefault(sid, dict(_blank(), _pct_max=None, _compacts=0))
        s["first"] = s["first"] or r.get("ts")
        s["last"] = r.get("ts")
        kind = r.get("kind")
        if kind == "usage":
            for k in ("ctx_pct", "ctx_tokens", "window", "cost_usd", "model"):
                if r.get(k) is not None:
                    s[k] = r[k]
            if r.get("billing") in ("subscription", "api"):
                s["billing"] = r["billing"]
            for k, v in (("peak_tokens", r.get("ctx_tokens")), ("_pct_max", r.get("ctx_pct"))):
                if _num(v) is not None:
                    s[k] = v if s[k] is None else max(s[k], v)
        elif kind == "compact":
            s["_compacts"] += 1
        elif kind == "peak":
            if _num(r.get("peak_tokens")) is not None:
                s["peak_tokens"] = r["peak_tokens"] if s["peak_tokens"] is None else \
                    max(s["peak_tokens"], r["peak_tokens"])
            s["compactions"] = max(s["compactions"], _num(r.get("compactions")) or 0)
        elif kind == "busy":
            s["busy"] = r.get("state")
    for s in sessions.values():
        s["compactions"] = max(s["compactions"], s.pop("_compacts"))
        pcts = [p for p in (s.pop("_pct_max"),) if p is not None]
        if s["peak_tokens"] is not None and s["window"]:
            pcts.append(round(100 * s["peak_tokens"] / s["window"]))
        s["peak_pct"] = max(pcts) if pcts else None
    costs = [s["cost_usd"] for s in sessions.values() if s["cost_usd"] is not None]
    peaks = [s["peak_pct"] for s in sessions.values() if s["peak_pct"] is not None]
    kinds = {s["billing"] for s in sessions.values()} - {"unknown"}
    return {"task": task, "sessions": sessions,
            "cost_usd": sum(costs) if costs else None,
            "compactions": sum(s["compactions"] for s in sessions.values()),
            "peak_pct": max(peaks) if peaks else None,
            "billing": kinds.pop() if len(kinds) == 1 else ("mixed" if kinds else "unknown")}
