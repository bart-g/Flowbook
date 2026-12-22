"""The manager turn-end guard (T29): no blind wait.

The manager may not end a turn while a task is `running` and no watcher process runs, because then
nothing wakes it when a worker stops. `running` only: a task at a gate or `blocked` waits for the
human, and the manager must be able to end its turn to ask him.

- It blocks once. When Claude Code says `stop_hook_active` (it already went on once because of a
  Stop hook), the turn may end, with a message, so it never loops.
- It runs only in a manager session: a session whose FLOWBOOK_ACTOR is set to anything but
  `manager:<id>` (a worker the adapter started) is skipped.
- The human switches it off for one session by typing `guard off for this session` as the whole
  prompt (and on again with `guard on for this session`). It is a sentence, not a `flowbook`
  command. The prompt hook marks that session id and blocks the prompt, so no model turn is spent.
  `/clear` makes a new session id, so the guard is on again. The hook input does not say who typed
  a prompt, so text sent into the pane by a program counts the same as the human's typing.
- A watcher is a process of the same user whose command runs `flowbook.adapters.watch` (read from
  `ps`). With `--prefix <p>` the guard counts only a watcher whose arguments name this project's
  workers: `--prefix <p>`, or an `--agent`, `--seen` or `--since` name that starts with `<p>`.
  The watcher is one-shot and the manager skill runs it in the foreground, so at a turn end this
  means a watcher started in the background, which wakes the manager when it exits.
- It is a reminder, not a barrier: a manager can get past it (docs/hooks.md).
- It fails open: if it cannot read the records or the process list, the turn ends, with a message.

Delivered with `claude --settings` from `settings.manager_settings(...)` (docs/hooks.md).
"""

import json
import os
import re
import subprocess

EVENTS = ("manager-stop", "manager-prompt")
LIVE_STATES = ("running",)
OFF_WORDS = "guard off for this session"
ON_WORDS = "guard on for this session"
PREFIX_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
NAMED = ("--agent", "--seen", "--since")       # watcher options whose value starts with a name
OFF_DIR = "guard-off"            # under <records>/usage/, the hook-written area
SESSION_RE = re.compile(r"^[A-Za-z0-9-]{1,128}$")
PS_TIMEOUT_S = 5
MAX_STDIN = 1 << 20


def _is_worker(env):
    actor = (env or {}).get("FLOWBOOK_ACTOR")
    return bool(actor) and not actor.startswith("manager:")


# ------------------------------------------------------------------------------ inputs

def live_tasks(project, cfg=None, records=None):
    """Ids of tasks in a live state, from the folded records (read only)."""
    from .. import board, config
    from .. import records as R
    cfg = cfg if cfg is not None else config.load_config(project)
    rs = R.settings(cfg, str(project))
    if records and os.path.realpath(records) != os.path.realpath(rs.path):
        raise ValueError(f"--records {records} is not the project's records folder {rs.path}")
    out = []
    for e in board.load(R.Records(rs)):
        if e.st is None:
            raise ValueError(f"task {e.task} cannot be read: {e.error}")
        if e.st.get("state") in LIVE_STATES:
            out.append(e.task)
    return out


def watchers(ps_text, uid, own_pid, prefix=None):
    """Pids of watcher processes in `ps -axww -o uid=,pid=,command=` output. With a prefix, only
    the watchers whose arguments name this project's workers."""
    out = []
    for line in ps_text.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        u, pid, words = int(parts[0]), int(parts[1]), parts[2].split()
        if u != uid or pid == own_pid or not words:
            continue
        if not os.path.basename(words[0]).startswith("python"):
            continue
        if any(_runs_watcher(words[i - 1], w) for i, w in enumerate(words) if i) and \
                (prefix is None or _names_prefix(words, prefix)):
            out.append(pid)
    return out


def _names_prefix(words, prefix):
    pairs = []
    for i, w in enumerate(words):
        if "=" in w and w.startswith("--"):
            pairs.append(tuple(w.split("=", 1)))
        elif i + 1 < len(words):
            pairs.append((w, words[i + 1]))
    return any((opt == "--prefix" and val == prefix) or
               (opt in NAMED and val.startswith(prefix)) for opt, val in pairs)


def _runs_watcher(before, word):
    """`-m flowbook.adapters.watch` (also `-Im`), `-mflowbook.adapters.watch`, or the script."""
    if word == "-mflowbook.adapters.watch" or word.endswith("flowbook/adapters/watch.py"):
        return True
    return word == "flowbook.adapters.watch" and before.startswith("-") and \
        not before.startswith("--") and before.endswith("m")


def watcher_running(prefix=None):
    p = subprocess.run(["ps", "-axww", "-o", "uid=,pid=,command="], capture_output=True,
                       text=True, timeout=PS_TIMEOUT_S)
    if p.returncode != 0:
        raise RuntimeError(f"ps exit {p.returncode}")
    return bool(watchers(p.stdout, os.getuid(), os.getpid(), prefix))


def _off_path(records, session):
    if not SESSION_RE.fullmatch(session or ""):
        raise ValueError("bad session id")
    return os.path.join(records, "usage", OFF_DIR, session)


def is_off(records, session):
    try:
        return os.path.isfile(_off_path(records, session))
    except ValueError:
        return False


# ------------------------------------------------------------------------------ decisions

def judge(event, env, tasks, watcher, off):
    """None to let the turn end quietly, or Claude Code's Stop answer."""
    if _is_worker(env) or off(event.get("session_id")):
        return None
    try:
        live = [t for t in tasks() if not isinstance(t, dict) or
                t.get("state", LIVE_STATES[0]) in LIVE_STATES]
        if not live:
            return None
        if watcher():
            return None
    except Exception as e:         # noqa: BLE001 - fail open; the error name only, no text
        return {"systemMessage": f"Flowbook turn-end guard could not check ({type(e).__name__}); "
                                 "the turn ends. Run `flowbook check` if this repeats."}
    names = ", ".join(t["task"] if isinstance(t, dict) else t for t in live)
    if event.get("stop_hook_active") is True:
        return {"systemMessage": f"Flowbook turn-end guard: {names} running and no watcher "
                                 "runs; the turn ended after one reminder."}
    return {"decision": "block", "reason":
            f"Flowbook turn-end guard: task(s) {names} are running and no watcher runs, so "
            "nothing would wake you when a worker stops. Run the watcher (docs/watcher.md) "
            "before you end the turn. If you must stop now, say so in one line and end the "
            "turn again. Only the human may switch this guard off (docs/hooks.md)."}


def _live_dicts(project, records):
    return [{"task": t} for t in live_tasks(project, records=records)]


def on_prompt(event, records, env):
    if _is_worker(env):
        return None
    text = event.get("prompt")
    words = " ".join(text.split()).lower() if isinstance(text, str) else ""
    if words not in (OFF_WORDS, ON_WORDS):
        return None
    path = _off_path(records, event.get("session_id"))
    if words == OFF_WORDS:
        try:
            if not os.path.isdir(records):          # never create the records folder itself
                raise FileNotFoundError(records)
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            with open(path, "w") as f:
                f.write("off\n")
        except OSError as e:
            return {"decision": "block", "reason": "Flowbook turn-end guard: could not switch "
                                                   f"off ({type(e).__name__}); it is still on."}
        reason = (f"Flowbook turn-end guard is off for this session. `{ON_WORDS}` turns it on "
                  "again; so does /clear or a new session.")
    else:
        if os.path.exists(path):
            os.remove(path)
        reason = "Flowbook turn-end guard is on for this session."
    return {"decision": "block", "reason": reason}


def _opts(argv):
    out, it = {}, iter(argv)
    for word in it:
        if word not in ("--project", "--records", "--prefix"):
            raise ValueError(f"unknown argument {word!r}")
        value = next(it)
        if word == "--prefix":
            if not PREFIX_RE.fullmatch(value):
                raise ValueError("bad --prefix")
            out["prefix"] = value
        else:
            out[word[2:]] = os.path.abspath(value)
    return (out["project"], out.get("records") or os.path.join(out["project"], ".flowbook",
                                                               "records"), out.get("prefix"))


def main(argv, stdin, stdout, env=None):
    """Always exit 0. Prints an answer only when it blocks or has a message."""
    env = os.environ if env is None else env
    answer = None
    try:
        if _is_worker(env):
            return 0
        project, records, prefix = _opts(argv[1:])
        event = json.loads(stdin.read(MAX_STDIN))
        if not isinstance(event, dict):
            raise ValueError("the hook input is not an object")
        if argv[0] == "manager-prompt":
            answer = on_prompt(event, records, env)
        elif argv[0] == "manager-stop":
            answer = judge(event, env, tasks=lambda: _live_dicts(project, records),
                           watcher=lambda: watcher_running(prefix),
                           off=lambda s: is_off(records, s))
    except Exception:              # noqa: BLE001 - fail open and silent
        answer = None
    if answer:
        stdout.write(json.dumps(answer))
    return 0
