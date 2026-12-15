"""The human channel (spec §7): the `tty` challenge (§7.2), one-time codes (§7.3), the notify
adapter, and the guard that ties a human answer to what the human was shown (§2.3 "Human channel
and the lock"). Owned by T07.

What this does and does not stop (§7.4, stated as written): it stops an agent that runs a
human-only command by mistake or as an ordinary step. It does not stop an agent running as the
same OS user that sets out on purpose to pass the tty check, for example by opening a
pseudo-terminal and reading the challenge. A `code` channel whose notify target the agent cannot
read is the strongest option in v1.

Notify adapter interface (`pack.notify`: a Python file, absolute or relative to `.flowbook/`):
- `target_id()` returns a short id of where messages go (it becomes the human actor id);
- `send(message)` shows the message to the human somewhere agents do not read.
"""

import datetime
import hashlib
import hmac
import importlib.util
import os
import pwd
import secrets
import select
import sys
import time

from . import events as E
from . import humanonly
from . import stamp as S
from .machine import Refused

# No look-alikes: no I, L, O, 0, 1. 31 characters; 16 of them carry 79 bits. The records hold the
# code's SHA-256, which any agent can read, so a code must be too long to find by trying values.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LEN = 16
CHALLENGE_LEN = 6


# ---------------------------------------------------------------- codes and challenges

def make_challenge():
    return "".join(secrets.choice(ALPHABET) for _ in range(CHALLENGE_LEN))


def make_code():
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LEN, 4))


def normalize(text):
    return "".join(ch for ch in (text or "").upper() if ch.isalnum())


def code_sha256(code):
    return hashlib.sha256(normalize(code).encode("ascii", errors="replace")).hexdigest()


# ---------------------------------------------------------------- the action a human approves

class Action:
    """One human-only action: the task, the event type, the arguments the human approves, and the
    stamp it was shown at. Free text (a comment, a reason) is not part of it."""

    def __init__(self, task, type_, args, title=None, labels=None):
        self.task, self.type, self.args = task, type_, dict(args)
        self.title, self.labels = title, dict(labels or {})
        self.stamp = None
        self.effects = []       # plain-words consequences, shown but not bound (they follow
        #                         from the bound arguments, e.g. a migration that removes a level)

    def bound(self):
        """What a code is bound to (§7.3 point 1): task, arguments and stamp."""
        return dict(self.args, task=self.task, stamp=self.stamp)

    def stamp_bound(self):
        """Cancel and supersede do not approve content, so they are not bound to the stamp
        (decision M1-7); their stamp is None."""
        return stamp_bound(self.type, self.args)


def stamp_bound(type_, args):
    return not (type_ == "task.cancelled"
                or (type_ == "task.closed" and args.get("resolution") == "superseded"))


def _fmt(key, value, labels):
    if key == "gate" and labels.get(value):
        return f'{value} (shown as "{labels[value]}")'
    if key == "drafts":
        return ", ".join(f"{d['n']} (sha256 {str(d.get('sha256'))[:12]})" for d in value)
    if key == "repos":
        return "; ".join(f"{r.get('id')} {r.get('branch')} at {r.get('worktree')}" for r in value)
    if key in ("from", "to", "config_version") and isinstance(value, str) and len(value) == 64:
        return value[:12]
    if isinstance(value, list):
        return "; ".join(str(v) for v in value) or "(none)"
    return str(value)


def describe(action):
    """Plain words: the task id and title, the event type and every bound argument (§7.3)."""
    lines = [f"{action.task} \"{action.title or ''}\": {action.type}"]
    for k in sorted(action.args):
        lines.append(f"  {k}: {_fmt(k, action.args[k], action.labels)}")
    for e in action.effects:
        lines.append(f"  effect: {e}")
    if not action.stamp_bound():
        lines.append("  stamp: not bound (this action does not approve content)")
    else:
        lines.append(f"  stamp: {S.short(action.stamp) if action.stamp else 'none (no worktree)'}")
    return "\n".join(lines)


# ---------------------------------------------------------------- tty (§7.2)

def _stdin_is_terminal():
    try:
        return os.isatty(sys.stdin.fileno())
    except (AttributeError, ValueError, OSError):
        return False


class _Tty:
    def __init__(self):
        self.fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        try:
            import termios
            termios.tcflush(self.fd, termios.TCIFLUSH)   # drop anything typed before the prompt
        except (ImportError, OSError):
            pass

    def write(self, text):
        os.write(self.fd, text.encode("utf-8"))

    def read_line(self, timeout):
        deadline, buf = time.monotonic() + timeout, b""
        while b"\n" not in buf and b"\r" not in buf:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([self.fd], [], [], left)
            if not ready:
                return None
            chunk = os.read(self.fd, 256)
            if not chunk:
                return None
            buf += chunk
        return buf.replace(b"\r", b"\n").split(b"\n")[0].decode("utf-8", errors="replace")

    def close(self):
        os.close(self.fd)


def _open_tty():
    return _Tty()


def _os_user():
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return str(os.getuid())


def tty_check(preview, timeout_s):
    """§7.2. Returns the human actor, or raises Refused. Runs before the records lock."""
    for var in ("FLOWBOOK_AGENT", "FLOWBOOK_ACTOR"):
        if var in os.environ:
            raise Refused(f"the human channel is closed: {var} is set, so this is an agent "
                          "session; nothing written")
    if not _stdin_is_terminal():
        raise Refused("the human channel needs your terminal: standard input is not a terminal "
                      "(or give a one-time code with --code); nothing written")
    try:
        term = _open_tty()
    except OSError as e:
        raise Refused(f"the human channel needs your terminal: /dev/tty does not open ({e}); "
                      "nothing written") from None
    try:
        challenge = make_challenge()
        term.write(f"{preview}\n\nType {challenge} to confirm (anything else refuses): ")
        typed = term.read_line(timeout_s)
        term.write("\n")
    finally:
        term.close()
    if typed is None:
        raise Refused(f"timed out: no answer within {timeout_s} s; nothing written")
    if not hmac.compare_digest(normalize(typed), challenge):
        raise Refused("the typed text does not match the challenge; nothing written")
    return {"kind": "human", "id": _os_user()}


# ---------------------------------------------------------------- notify and codes (§7.3)

def load_notify(root, cfg):
    """The notify adapter module, or None when `pack.notify` is not set."""
    path = (cfg.get("pack") or {}).get("notify")
    if not path:
        return None
    full = path if os.path.isabs(path) else os.path.join(root, ".flowbook", path)
    if not os.path.isfile(full):
        raise Refused(f"notify adapter {path!r} does not exist")
    spec = importlib.util.spec_from_file_location("flowbook_pack_notify", full)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "send", None)) or not callable(getattr(mod, "target_id", None)):
        raise Refused(f"notify adapter {path!r} needs target_id() and send(message)")
    return mod


def _parse_ts(ts):
    return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)


def _expires(ctx):
    ttl = (ctx.config.get("approval") or {}).get("code_ttl_min", 30)
    return (_parse_ts(ctx.clock()) + datetime.timedelta(minutes=ttl)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _issued_event(ctx, action, code):
    return {"type": "approval.code_issued", "actor": dict(E.CLI_ACTOR), "channel": "agent",
            "data": {"action": action.type, "code_sha256": code_sha256(code),
                     "expires": _expires(ctx), "bound": action.bound()}}


def message(action, code, expires):
    return (f"Flowbook approval code for {action.task}\n\n{describe(action)}\n\n"
            f"code: {code}\nexpires: {expires}\n"
            "Give this code only to approve exactly the action above.")


def safe_stamp(env):
    try:
        return env.stamp()
    except Refused:
        return None


def issue(ctx, task, bound_fn, args):
    """`approval request` (§7.3 points 1 and 2): record `approval.code_issued` with the code's
    SHA-256 only, then hand the code to the notify adapter. Returns (target id, action). The code
    is never returned, printed or written to the records."""
    from . import ops
    if (ctx.config.get("pack") or {}).get("notify") is None:
        raise Refused("no notify adapter is configured (pack.notify), so only the tty channel "
                      "exists (§7.3); nothing written")
    adapter = load_notify(ctx.root, ctx.config)
    held = {}

    def build(st, env):
        if not st["exists"]:
            raise Refused(f"task {task} does not exist")
        action = bound_fn(ctx, st, args)
        action.stamp = safe_stamp(env) if action.stamp_bound() else None
        held["action"], held["code"] = action, make_code()
        ev = _issued_event(ctx, action, held["code"])
        held["expires"] = ev["data"]["expires"]
        return [ev]
    ops._transact(ctx, task, build)
    action = held["action"]
    try:
        adapter.send(message(action, held.pop("code"), held["expires"]))
        target = str(adapter.target_id())
    except Exception as e:     # noqa: BLE001 - a pack adapter may raise anything
        raise Refused(f"the notify adapter failed ({type(e).__name__}); the code was recorded "
                      "but not delivered; ask for a new one") from None
    return target, action


def gate_codes(ctx, st, batch):
    """§7.3 point 1: `gate.requested` asks for codes on its own when a notify adapter exists: one
    for `yes` and one for `changes`. Returns (code events, messages to send after the write)."""
    reqs = [e for e in batch if e["type"] == "gate.requested"]
    if not reqs or not (ctx.config.get("pack") or {}).get("notify"):
        return [], []
    from . import machine as M
    cfg = ctx.config if st["config_version"] in (None, ctx.version) \
        else ctx.records.load_snapshot(st["config_version"])
    labels = {}
    try:
        labels = {k: g.get("label") for k, g in M.gates_of(M.flow_def(cfg, st["flow"])).items()}
    except Refused:
        pass
    evs, msgs = [], []
    for req in reqs:
        for answer in ("yes", "changes"):
            action = Action(st["task"], "gate.answered", {"gate": req["data"]["gate"],
                                                          "answer": answer},
                            title=st["title"], labels=labels)
            action.stamp = req["data"].get("stamp")
            code = make_code()
            ev = _issued_event(ctx, action, code)
            evs.append(ev)
            msgs.append(message(action, code, ev["data"]["expires"]))
    return evs, msgs


def deliver(ctx, msgs):
    """Send messages after the write. A failure is reported, never fatal: ask for a code again."""
    if not msgs:
        return
    try:
        adapter = load_notify(ctx.root, ctx.config)
        for m in msgs:
            adapter.send(m)
    except Exception as e:     # noqa: BLE001 - a pack adapter may raise anything
        print(f"flowbook: warning: the notify adapter failed ({type(e).__name__}); the codes "
              "were not delivered; ask for a new code with `flowbook record approval`",
              file=sys.stderr)


# ---------------------------------------------------------------- the guard (§2.3, §7.3)

class Guard:
    """Runs under the records lock, after the batch is planned. It refuses unless the human event
    still matches what the human approved: same task, type and arguments, same stamp. With a code
    it also checks the code and adds `approval.code_used` to the same batch."""

    def __init__(self, action, code=None):
        self.action, self.code = action, code

    def __call__(self, ctx, task, prior, batch, env, replan):
        a = self.action
        ev = next((e for e in batch if e["type"] == a.type
                   and e["actor"].get("kind") == "human"), None)
        if ev is None or task != a.task:
            raise Refused("the human event is not the approved action; nothing written")
        for k, v in a.args.items():
            if ev["data"].get(k) != v:
                raise Refused(f"{k} changed since you were shown it; nothing written; you are "
                              "asked again: run the command again")
        now = safe_stamp(env) if a.stamp_bound() else None
        if now != a.stamp:
            raise Refused(f"the worktree changed since you were shown this (stamp "
                          f"{S.short(a.stamp) if a.stamp else 'none'}, now "
                          f"{S.short(now) if now else 'none'}); nothing written; you are asked "
                          "again: run the command again")
        if self.code is None:
            return batch
        sha = code_sha256(self.code)
        issued = [e for e in prior if e["type"] == "approval.code_issued"
                  and e["data"].get("code_sha256") == sha]
        if not issued:
            raise Refused(f"this code was not issued for task {task}; nothing written")
        if any(e["type"] == "approval.code_used" and e["data"].get("code_sha256") == sha
               for e in prior):
            raise Refused("this code was used already; ask for a new one; nothing written")
        d = issued[-1]["data"]
        if _parse_ts(ctx.clock()) >= _parse_ts(d["expires"]):
            raise Refused(f"this code expired at {d['expires']}; ask for a new one; nothing "
                          "written")
        bound = a.bound()
        if d["action"] != a.type or {k: v for k, v in d["bound"].items() if k != "stamp"} != \
                {k: v for k, v in bound.items() if k != "stamp"}:
            shown = Action(task, d["action"], {k: v for k, v in d["bound"].items()
                                               if k not in ("task", "stamp")})
            shown.stamp = d["bound"].get("stamp")
            raise Refused("this code approves something else: "
                          + describe(shown).replace("\n", ";") + "; nothing written")
        if d["bound"].get("stamp") != bound["stamp"]:
            raise Refused("the worktree stamp changed since the code was issued; the code no "
                          "longer applies; ask for a new one; nothing written")
        if d["action"] not in humanonly.ACTIONS:
            raise Refused("this code does not bind a human-only action; nothing written")
        if d["action"] == "gate.answered":
            # A gate code answers the request it was issued for (§7.3 point 3: the answer is
            # fixed when the code is issued). After a new request of the same gate, the codes of
            # earlier requests no longer apply (review S2).
            req = [e["seq"] for e in prior if e["type"] == "gate.requested"
                   and e["data"].get("gate") == d["bound"].get("gate")]
            if req and issued[-1]["seq"] < req[-1]:
                raise Refused(f"this code was issued for an earlier request of gate "
                              f"{d['bound'].get('gate')}; the gate was asked again since; use a "
                              "code from the latest request; nothing written")
        if not stamp_bound(d["action"], d["bound"]):
            # Cancel and supersede codes have no stamp (M1-7); a reopen ends them instead (M1-9).
            reopened = [e["seq"] for e in prior if e["type"] == "task.reopened"]
            if reopened and issued[-1]["seq"] < reopened[-1]:
                raise Refused("this code was issued before the task was reopened; ask for a new "
                              "one; nothing written")
        seq = len(prior) + 1 + batch.index(ev)
        return replan([{"type": "approval.code_used", "actor": dict(E.CLI_ACTOR),
                        "channel": "agent", "data": {"code_sha256": sha, "event_seq": seq}}])
