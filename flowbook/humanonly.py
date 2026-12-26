"""The human-only events (spec §7.1) and invariant C4 (spec §10).

One list, used by the state machine (`machine._check_actor`), by `wf check` (C4) and by the
approval channel (which actions a code may bind). Owned by T07.
"""

from . import events as E

# §7.1. These MUST arrive through a human channel (`tty` or `code`), whatever flags are given.
HUMAN_ONLY = frozenset({
    "gate.answered", "level.lowered", "outbox.approved", "task.cancelled", "task.retyped",
    "task.reopened", "task.criteria_changed", "task.config_migrated",
})

# Event types a one-time code may be bound to (§3.4 `approval.code_issued.action`): every
# human-only event, including the two that are human-only only for some data, and `outbox.posted`,
# which is human-only unless a pack adapter (`cli`) writes it (`events.CATALOGUE` allows no other).
ACTIONS = HUMAN_ONLY | {"task.closed", "question.answered", "outbox.posted"}


def is_human_only(type_, data):
    """True when an event of this type with this data must come through a human channel."""
    data = data or {}
    return type_ in HUMAN_ONLY \
        or (type_ == "task.closed" and data.get("resolution") == "superseded") \
        or (type_ == "question.answered" and not data.get("relayed"))


def c4_problems(evs):
    """C4: every human-only event has channel `tty` or `code`. A `code` event also needs an
    `approval.code_used` in its own batch that names an earlier `approval.code_issued` (§7.3).
    Returns a list of (seq, message)."""
    out = []
    issued = set()
    batches = {}
    for ev in evs:
        b = ev.get("batch")
        key = b["first"] if isinstance(b, dict) and "first" in b else ev.get("seq")
        batches.setdefault(key, []).append(ev)
    for ev in evs:
        t, data, ch = ev.get("type"), ev.get("data") or {}, ev.get("channel")
        if t == "approval.code_issued":
            issued.add(data.get("code_sha256"))
        if is_human_only(t, data) and ch not in E.HUMAN_CHANNELS:
            out.append((ev.get("seq"), f"{t} is human-only but came on channel {ch!r}"))
        if ch == "code":
            b = ev.get("batch")
            key = b["first"] if isinstance(b, dict) and "first" in b else ev.get("seq")
            used = [u for u in batches.get(key, []) if u.get("type") == "approval.code_used"]
            if not used or not any((u.get("data") or {}).get("code_sha256") in issued
                                   for u in used):
                out.append((ev.get("seq"), f"{t} came on channel 'code' without an "
                                           "approval.code_used for an issued code in its batch"))
    return out
