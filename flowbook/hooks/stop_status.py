"""H4: a turn ends only with a `STATUS:` line (the report format of spec §11.1).

Reads the last assistant text: `last_assistant_message` when Claude Code sends it, otherwise the
last assistant entry with text in the transcript (`transcript_path`). Without a line that starts
with `STATUS:` and a value, the Stop hook answers `{"decision": "block"}` and Claude goes on.

When `stop_hook_active` is true, Claude Code already went on once because of a Stop hook. Then
the turn may end, with a `systemMessage` that says the line is missing, so a model that cannot
comply does not loop and spend quota. T29 adds more Stop work; this module stays separate.
"""

import json
import re

STATUS_LINE = re.compile(r"(?m)^[ \t>*_`#-]*STATUS:[*_`]*[ \t]*[^\s*_`]")
TAIL_BYTES = 4 << 20
ASK = ("End your turn with the report: a line that starts with `STATUS:` (Working, Waiting, "
       "Blocked or Done), then `DONE:` and `NEXT:`.")


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def last_text(event):
    if isinstance(event.get("last_assistant_message"), str):
        return event["last_assistant_message"]
    with open(event.get("transcript_path") or "", "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "assistant":
            continue
        text = _text((entry.get("message") or {}).get("content"))
        if text.strip():
            return text
    return ""


def judge(event):
    """None when the turn may end; otherwise Claude Code's Stop answer."""
    try:
        text = last_text(event)
    except OSError as e:
        text, note = "", f" (the transcript did not open: {e})"
    else:
        note = ""
    if STATUS_LINE.search(text):
        return None
    if event.get("stop_hook_active") is True:
        return {"systemMessage": "Flowbook hook H4: the turn ended without a `STATUS:` line, "
                                 "after one reminder." + note}
    return {"decision": "block", "reason": "Flowbook hook H4: no `STATUS:` line" + note + ". " + ASK}
