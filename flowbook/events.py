"""Event envelope, canonical form and hash chain (spec §3)."""

import datetime
import hashlib
import json

VERSION = 1
ZERO_HASH = "0" * 64
ENVELOPE_KEYS = ("v", "seq", "ts", "task", "type", "actor", "channel", "data", "prev", "hash")
ACTOR_KINDS = ("human", "manager", "worker", "subagent", "cli", "hook")
CHANNELS = ("agent", "tty", "code")
HUMAN_CHANNELS = ("tty", "code")

# Who may write each event type (§3.4). "H" means human-only through a human channel.
# "any" means every actor kind. A type listing "H" among others accepts a human on a human channel.
# `cli` on `attempt.aborted` and `outbox.withdrawn` is allowed only inside a `task.cancelled` batch
# (Bart's decision M1-1, option A); `machine._check_actor` enforces that.
CATALOGUE = {
    "task.created": ("manager", "H"),
    "task.assigned": ("manager",),
    "task.updated": ("manager",),
    "task.repos_changed": ("manager", "H"),
    "task.criteria_changed": ("H",),
    "task.config_migrated": ("H",),
    "stage.started": ("manager", "worker"),
    "attempt.aborted": ("manager", "H", "cli"),
    "contract.failed": ("cli",),
    "stage.done": ("worker", "manager"),
    "stage.blocked": ("worker", "manager"),
    "stage.unblocked": ("worker", "manager"),
    "gate.requested": ("cli",),
    "gate.answered": ("H",),
    "gate.withdrawn": ("cli",),
    "level.raised": ("manager", "worker", "cli", "H"),
    "level.lowered": ("H",),
    "evidence.added": ("worker", "cli"),
    "question.asked": ("worker", "manager"),
    "question.answered": ("H", "manager"),
    "note.added": ("any",),
    "correction.added": ("worker", "manager", "H"),
    "lesson.added": ("worker", "manager", "H"),
    "outbox.drafted": ("worker", "manager"),
    "outbox.approved": ("H",),
    "outbox.posted": ("H", "cli"),
    "outbox.withdrawn": ("worker", "manager", "H", "cli"),
    "task.shipped": ("manager",),
    "round.started": ("manager",),
    "cancel.requested": ("worker", "manager"),
    "task.cancelled": ("H",),
    "task.retyped": ("H",),
    "task.closed": ("manager", "H"),
    "task.reopened": ("H",),
    "approval.code_issued": ("cli",),
    "approval.code_used": ("cli",),
    "score.written": ("cli",),
    "record.repaired": ("cli",),
}

CLI_ACTOR = {"kind": "cli", "id": "flowbook"}
CANCEL_BATCH_ONLY = ("attempt.aborted", "outbox.withdrawn")   # `cli` only in a cancel batch


class EnvelopeError(ValueError):
    pass


def canonical(obj):
    """§3.2 canonical form."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def line(event):
    """The bytes of one event on disk."""
    return canonical(event) + b"\n"


def compute_hash(event):
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


def seal(event, prev):
    """§3.3: set prev, then hash. Returns a new dict."""
    ev = {k: v for k, v in event.items() if k not in ("hash", "prev")}
    ev["prev"] = prev
    ev["hash"] = compute_hash(ev)
    return ev


def verify_chain(evs):
    """Return the first bad seq, or None when the chain verifies (§3.3)."""
    prev = ZERO_HASH
    for i, ev in enumerate(evs, start=1):
        if not isinstance(ev, dict) or ev.get("seq") != i or ev.get("prev") != prev \
                or ev.get("hash") != compute_hash(ev):
            return i
        prev = ev["hash"]
    return None


def check_envelope(ev):
    """Raise EnvelopeError for a missing key, an unknown `v` or an unknown `type` (§3.1)."""
    for key in ENVELOPE_KEYS:
        if key not in ev:
            raise EnvelopeError(f"seq {ev.get('seq')}: missing key {key!r}")
    if ev["v"] != VERSION:
        raise EnvelopeError(f"seq {ev['seq']}: unknown envelope version v={ev['v']!r}")
    if ev["type"] not in CATALOGUE:
        raise EnvelopeError(f"seq {ev['seq']}: unknown event type {ev['type']!r}")
    actor = ev["actor"]
    if not isinstance(actor, dict) or actor.get("kind") not in ACTOR_KINDS \
            or not isinstance(actor.get("id"), str):
        raise EnvelopeError(f"seq {ev['seq']}: bad actor {actor!r}")
    if ev["channel"] not in CHANNELS:
        raise EnvelopeError(f"seq {ev['seq']}: unknown channel {ev['channel']!r}")
    if not isinstance(ev["data"], dict):
        raise EnvelopeError(f"seq {ev['seq']}: data must be an object")


def now_ts():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
