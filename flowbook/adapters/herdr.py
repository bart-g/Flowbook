"""Herdr backend adapter (Herdr 0.9.0, socket protocol 22; measured in the T02 spike and T14 live).

The only module (with its fake) that names Herdr. It talks to the Herdr server over its Unix socket:
newline-delimited JSON, one connection per call, so a dropped socket fails one call and the next
call connects again. The operations are listed in flowbook/adapters/__init__.py; the input checks
are in flowbook/adapters/guards.py.

Safety rules (G1 decisions 10 and 13, T02 findings, T14 review):
- The folder-trust dialog is never answered; spawn refuses and asks for a human.
- Every agent starts in a pane that spawn made in the same call. No operation starts an agent in a
  given pane, so a pane whose last agent was killed or crashed is never reused.
- Text (a prompt, a doorbell, /exit) goes only to an agent whose turn has ended (idle or done), and
  only after a screen read that shows no dialog. A working agent can open a dialog at any moment,
  and an Enter or a digit would answer it.
- Control keys are only interrupt and escape: they cancel a dialog, never accept one.
- Stop never kills: /exit, then the agent must be gone, then the pane is closed.
- A dirty worktree is never removed; the adapter has no force option.
"""

import json
import os
import socket
import time

from flowbook.adapters.guards import (ACTOR_RE, KINDS, MODEL_RE, NAME_RE, Refused, check, check_args,
                                      check_branch, check_text, classify_screen, inbox_dir)
from flowbook.adapters.hook_file import HookFile

__all__ = ["CAPABILITIES", "DOORBELL", "HerdrBackend", "HerdrError", "Refused", "SocketTransport",
           "Unreachable", "classify_screen", "error_of", "inbox_dir", "socket_path"]

MIN_PROTOCOL = 22
TESTED_PROTOCOL = 22
CONTROL_KEYS = ("ctrl+c", "escape")    # note: twice escape at an idle prompt may open a menu
TO_HERDR = {"agent_waiting_input": "blocked"}
FROM_HERDR = {"blocked": "agent_waiting_input"}
STATES = ("working", "idle", "done", "agent_waiting_input", "unknown")
TURN_ENDED = ("idle", "done")
START_TIMEOUT_S = (3, 300)             # agent.start timeout_ms: more than 3000, at most 300000
DOORBELL = "[flowbook] New message for you in {path} - read it, then go on."


def _cap(can, note, tested=True, policy=None):
    return dict({"can": can, "tested": tested, "note": note}, **{"policy": policy} if policy else {})


# What Herdr can do for Flowbook; "policy" says where the adapter chooses not to use a feature.
CAPABILITIES = {
    "spawn_in_worktree": _cap(True, "worktree.create, then a new pane by pane.split"),
    "env_per_agent": _cap(True, "pane.split env reaches the agent (ps eww, T14 live)"),
    "model_per_agent": _cap(True, "native args, e.g. --model haiku; Herdr does not report it"),
    "prompt_and_wait": _cap(True, "agent.prompt with wait; done and idle both end a turn"),
    "dialog_detection": _cap(True, "blocked = agent_waiting_input; 41 of 41 in healthy panes, "
                                   "0 of 6 in a pane whose agent was killed (T02)"),
    "dialog_kind": _cap(False, "Herdr does not say which dialog; the adapter reads the screen"),
    "control_keys": _cap(True, "agent.send_keys; ctrl+c freed a hung tool call in 0.4 s (T14)"),
    "read_screen": _cap(True, "agent.read, visible text"),
    "native_stop": _cap(False, "no stop command; /exit, agent_not_found, pane.close"),
    "trust_dialog_auto": _cap(True, "keys can answer it", policy="never: a human accepts it"),
    "dirty_worktree_remove": _cap(True, "worktree.remove with force", policy="never: no force; "
                                        "a human runs it by hand; the branch is kept"),
    "event_stream": _cap(True, "events.subscribe exists and ends silently on a server stop; this "
                               "adapter offers no event operation; T28 builds one, with a poll"),
    "start_waits_ready": _cap(False, "agent.start answers at once (launch_pending); spawn polls"),
    "agents_survive_restart": _cap(False, "a server stop killed a working Claude (T14 live)"),
    "crash_vs_exit": _cap(False, "both look the same; a death mid-turn reads done (T14 live)"),
    "agent_session_id": _cap(False, "report-agent-session did not set it (T02)"),
    "context_usage": _cap(False, "not from Herdr; the client adapter reads it"),
    "auto_compaction_seen": _cap(False, "runs inside a turn; Herdr shows a turn ending done"),
    "remote_machine": _cap(False, "not tried", tested=False),
}


class HerdrError(Exception):
    """An error reply from Herdr, with its error code."""

    def __init__(self, code, message=""):
        super().__init__(f"{code}: {message}")
        self.code = code


class Unreachable(HerdrError):
    """No usable answer: the server is down, the socket dropped, or the reply was bad."""
    def __init__(self, message):
        super().__init__("unreachable", message)


def error_of(err):
    """The HerdrError of a reply's `error`: an object with a code, or a plain string, or empty."""
    err = err if isinstance(err, dict) else {"message": "" if err is None else str(err)}
    return HerdrError(str(err.get("code") or "error"), str(err.get("message") or ""))


def socket_path(session=None):
    """The socket of a named session, or of the session this process runs in."""
    base = os.path.join(os.path.expanduser("~"), ".config", "herdr")
    if session:
        return os.path.join(base, "sessions", session, "herdr.sock")
    return os.environ.get("HERDR_SOCKET_PATH") or os.path.join(base, "herdr.sock")


class SocketTransport:
    def __init__(self, path=None, timeout_s=30):
        self.path = path or socket_path()
        self.timeout_s = timeout_s
        self.n = 0

    def call(self, method, params=None, timeout=None):
        self.n += 1
        req = {"id": f"flowbook:{self.n}", "method": method, "params": params or {}}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout or self.timeout_s)
                s.connect(self.path)
                with s.makefile("rwb") as f:
                    f.write((json.dumps(req) + "\n").encode())
                    f.flush()
                    line = f.readline()
        except OSError as e:
            raise Unreachable(f"{method}: {e}") from None
        if not line:
            raise Unreachable(f"{method}: connection closed without a reply")
        try:
            msg = json.loads(line)
        except ValueError:
            raise Unreachable(f"{method}: reply is not JSON: {line[:80]!r}") from None
        if not isinstance(msg, dict) or msg.get("id") != req["id"]:
            raise Unreachable(f"{method}: reply id does not match the request id {req['id']}")
        if "error" in msg:
            raise error_of(msg["error"])
        return msg.get("result") or {}


class HerdrBackend:
    CAPABILITIES = CAPABILITIES

    def __init__(self, transport=None, poll_s=0.5):
        self.t = transport or SocketTransport()
        self.poll_s = poll_s
        self.checked = None

    # -- plumbing --------------------------------------------------------------------------------
    def _call(self, method, timeout=None, **params):
        if self.checked is None:
            self.check()
        return self.t.call(method, params, timeout) if timeout else self.t.call(method, params)

    @staticmethod
    def view(agent):
        state = agent.get("agent_status", "unknown")
        return {"name": agent.get("name"), "state": FROM_HERDR.get(state, state),
                "pane": agent.get("pane_id"), "workspace": agent.get("workspace_id"),
                "path": agent.get("cwd"), "seq": agent.get("state_change_seq")}

    def _guard(self, name):
        """Refuse unless the turn has ended, the screen was read, and it shows no dialog."""
        st = self.status(name)
        if st["state"] == "gone":
            raise Refused("gone", f"agent {name} is gone (exited, crashed or killed)")
        if st["state"] == "agent_waiting_input":
            raise Refused("dialog", f"agent {name} waits for a person (Herdr: blocked); nothing sent")
        if st["state"] not in TURN_ENDED:
            raise Refused("busy", f"agent {name} is {st['state']}; text goes only to an agent whose "
                                  "turn has ended; nothing was sent")
        screen = self.read(name)
        if not (screen["text"] or "").strip():
            raise Refused("no_screen", f"the screen of {name} could not be read; nothing was sent")
        if screen["dialog"]:
            raise Refused("dialog", f"agent {name} shows a dialog ({screen['dialog']}); a person "
                                    "must answer it first; nothing was sent")
        return st

    def _gone_after(self, view):
        """A turn that ended may hide a death: Herdr reads done for a dead agent (T14 live)."""
        if view["state"] in TURN_ENDED and self.status(view["name"])["state"] == "gone":
            return {"name": view["name"], "state": "gone"}
        return view

    # -- operations ------------------------------------------------------------------------------
    def check(self):
        r = self.t.call("ping", {})
        proto = int(r.get("protocol", 0))
        if proto < MIN_PROTOCOL:
            raise Refused("protocol_too_old",
                          f"Herdr protocol {proto} is older than {MIN_PROTOCOL}; upgrade Herdr")
        self.checked = {"version": r.get("version"), "protocol": proto,
                        "tested": proto == TESTED_PROTOCOL}
        return self.checked

    def spawn(self, name, *, model, actor, task, hook_settings, repo_workspace=None, repo=None,
              branch=None, base=None, path=None, workspace=None, args=(), kind="claude", timeout_s=60):
        """Start agent `name` for `task` in a new pane of a new worktree or of `workspace`, always with
        its hook settings file (M2-10, M2-14, hook_file.py). The bare root pane never hosts an agent."""
        check(NAME_RE, name, "bad_name", "agent name")
        check(ACTOR_RE, actor, "bad_actor", "actor (<kind>:<id>)")
        check(MODEL_RE, model, "bad_model", "model")
        if kind not in KINDS:
            raise Refused("bad_kind", f"kind {kind!r} must be one of {KINDS}")
        hooks = HookFile(hook_settings, path, task, repo, name)     # checked now, written at start
        argv = hooks.argv(kind, model, check_args(args))           # and the start line's length
        if not START_TIMEOUT_S[0] < timeout_s <= START_TIMEOUT_S[1]:
            raise Refused("bad_timeout", f"timeout_s must be more than {START_TIMEOUT_S[0]} and at "
                                         f"most {START_TIMEOUT_S[1]}")
        if workspace is None:
            if not (branch and base and path and (repo_workspace or repo) and os.path.isabs(path)):
                raise Refused("bad_args", "a new worktree needs repo_workspace or repo, branch, "
                                          "base and an absolute path")
            check_branch(branch)
            check_branch(base)
        if self.status(name)["state"] != "gone":
            raise Refused("name_in_use", f"an agent named {name} is still running; stop it first")
        root = None
        if workspace is None:
            r = self._call("worktree.create", workspace_id=repo_workspace, branch=branch, base=base,
                           cwd=None if repo_workspace else repo, path=path, label=name, focus=False)
            workspace, root = r["workspace"]["workspace_id"], r["root_pane"]["pane_id"]
        env = {"FLOWBOOK_ACTOR": actor, "FLOWBOOK_AGENT": "1"}
        split = {"target_pane_id": root} if root else {"workspace_id": workspace}
        pane = self._call("pane.split", direction="right", env=env, cwd=path, focus=False,
                          **split)["pane"]["pane_id"]
        r = hooks.start(lambda: self._start(name, kind, pane, argv, timeout_s))  # file, then start
        view = self._ready(name, pane, workspace, timeout_s)
        return dict(view, argv=r.get("argv"), workspace=view["workspace"] or workspace,
                    path=path or view["path"])

    def _start(self, name, kind, pane, argv, timeout_s, shell_wait_s=15):
        """agent.start in the pane spawn just made; its new shell may need a moment to come up."""
        deadline = time.monotonic() + shell_wait_s
        while True:
            try:
                return self._call("agent.start", timeout=timeout_s + 15, name=name, kind=kind,
                                  pane_id=pane, args=argv, timeout_ms=timeout_s * 1000)
            except HerdrError as e:
                if e.code != "agent_pane_busy" or time.monotonic() >= deadline:
                    raise
                time.sleep(self.poll_s)

    def _ready(self, name, pane, workspace, timeout_s):
        """agent.start answers at once (launch_pending). Wait for idle; refuse on a startup dialog."""
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                agent = self._call("agent.get", target=name)["agent"]
            except HerdrError as e:
                if e.code != "agent_not_found":
                    raise
                raise Refused("not_ready", f"agent {name} exited while it started") from None
            view = self.view(agent)
            if not agent.get("launch_pending") and view["state"] in TURN_ENDED:
                return view
            if view["state"] == "agent_waiting_input" or time.monotonic() >= deadline:
                text = self._call("pane.read", pane_id=pane, source="visible", lines=40)
                dialog = classify_screen(text.get("read", text).get("text") or "")
                if dialog == "trust":
                    raise Refused("trust_dialog",
                                  f"Claude asks whether to trust the folder of {name} (workspace "
                                  f"{workspace}). The adapter never answers it: a human must accept "
                                  "it once for this repository")
                raise Refused("not_ready", f"agent {name} is not ready (state {view['state']}, "
                                           f"dialog {dialog}); a person must look at it")
            time.sleep(self.poll_s)

    def send(self, name, text, timeout_s=600):
        """One prompt to an idle agent, after a screen read; returns the state at the turn end."""
        check_text(text)
        self._guard(name)
        wait = {"until": ["idle", "done", "blocked"], "timeout_ms": timeout_s * 1000}
        try:
            r = self._call("agent.prompt", timeout=timeout_s + 15, target=name, text=text, wait=wait)
        except HerdrError as e:
            if e.code in ("agent_not_running", "agent_not_found"):
                return {"name": name, "state": "gone"}
            if e.code == "agent_blocked":
                raise Refused("dialog", f"agent {name} shows a dialog; nothing was sent") from None
            if e.code == "agent_not_ready":
                raise Refused("not_ready", f"agent {name} is not ready for prompts: {e}") from None
            if e.code in ("agent_prompt_stalled", "timeout"):
                return dict(self.status(name), timed_out=e.code == "timeout")
            raise
        return self._gone_after(self.view(r["agent"]))

    def control(self, name, key):
        """One control key (interrupt or escape). Never Enter, arrows, digits or text."""
        if key not in CONTROL_KEYS:
            raise Refused("bad_key", f"control key {key!r} not allowed; use one of {CONTROL_KEYS}")
        try:
            self._call("agent.send_keys", target=name, keys=[key])
        except HerdrError as e:
            if e.code == "agent_not_found":
                raise Refused("gone", f"agent {name} is gone") from None
            raise
        return {"name": name, "sent": key}

    def wait(self, name, until, timeout_s=600):
        bad = [s for s in until if s not in STATES]
        if bad:
            raise Refused("bad_state", f"unknown states {bad}; use {STATES}")
        try:
            r = self._call("agent.wait", timeout=timeout_s + 15, target=name,
                           until=[TO_HERDR.get(s, s) for s in until], timeout_ms=timeout_s * 1000)
        except HerdrError as e:
            if e.code == "timeout":
                return dict(self.status(name), timed_out=True)
            if e.code == "agent_not_found":
                return {"name": name, "state": "gone"}
            raise
        return dict(self._gone_after(self.view(r["agent"])), timed_out=False)

    def read(self, name, lines=40):
        """The visible screen. `text` is None when the reply has no text."""
        r = self._call("agent.read", target=name, source="visible", lines=lines)
        text = r.get("read", r).get("text")
        return {"name": name, "text": text, "dialog": classify_screen(text) if text else None}

    def status(self, name):
        try:
            return self.view(self._call("agent.get", target=name)["agent"])
        except HerdrError as e:
            if e.code == "agent_not_found":
                return {"name": name, "state": "gone"}
            raise

    def stop(self, name, grace_s=15):
        """/exit to an idle agent, wait until it is gone, then close its pane. Never kills."""
        st = self._guard(name)
        try:
            self._call("agent.prompt", timeout=30, target=name, text="/exit",
                       wait={"until": ["idle", "done"], "timeout_ms": 10000})
        except HerdrError as e:
            if e.code not in ("agent_not_running", "agent_prompt_stalled", "timeout", "agent_not_found"):
                raise
        deadline = time.monotonic() + grace_s
        while self.status(name)["state"] != "gone":
            if time.monotonic() >= deadline:
                raise Refused("still_running",
                              f"agent {name} still runs after /exit; try control ctrl+c, then stop "
                              "again; the adapter never kills an agent")
            time.sleep(self.poll_s)
        self._call("pane.close", pane_id=st["pane"])
        return {"stopped": True, "pane": st["pane"]}

    def close_pane(self, record):
        """Close the pane of an agent that is gone, from its spawn `record`. Only a bare shell."""
        name, pane = record["name"], record["pane"]
        info = self._call("pane.process_info", pane_id=pane)["process_info"]
        cwd = (info.get("foreground_processes") or [{}])[0].get("cwd")
        if pane.split(":")[0] != record["workspace"] or not cwd or (
                os.path.realpath(cwd) != os.path.realpath(record.get("path") or "")):
            raise Refused("not_this_pane", f"pane {pane} is not in {record['workspace']} at "
                                           f"{record.get('path')}; nothing was closed")
        st = self.status(name)
        if st["state"] != "gone" and st["pane"] == pane:
            raise Refused("agent_running", f"agent {name} still runs in {pane}; use stop")
        if info.get("foreground_process_group_id") != info.get("shell_pid"):
            raise Refused("pane_busy", f"pane {pane} still runs a program; a person must look at it")
        self._call("pane.close", pane_id=pane)
        return {"closed": True, "pane": pane}

    def remove_worktree(self, workspace):
        """Remove the worktree of `workspace`. Refuses a dirty tree. Git keeps the branch."""
        try:
            r = self._call("worktree.remove", workspace_id=workspace, force=False)
        except HerdrError as e:
            if e.code == "dirty_worktree_requires_force":
                raise Refused("dirty_worktree",
                              f"the worktree of {workspace} has changed or untracked files. Nothing "
                              "was removed. Only a human may discard them, by hand: herdr worktree "
                              f"remove --workspace {workspace} --force") from None
            raise
        return {"workspace": workspace, "path": r.get("path"), "forced": False, "branch_kept": True}

    def steer(self, name, text, worktree, task, staging=".flowbook/staging", timeout_s=30):
        """Write the next numbered message to the task's inbox, then ring a one-line doorbell.

        If the agent is not idle, or a dialog shows, the message stays queued (rung False). Call
        again with text=None to ring for the newest message once the turn has ended.
        """
        inbox = inbox_dir(worktree, task, staging)
        os.makedirs(inbox, exist_ok=True)
        nums = [int(f[:-3]) for f in os.listdir(inbox) if f[:-3].isdigit() and f.endswith(".md")]
        n = max(nums, default=0)
        if text is None:
            if not n:
                raise Refused("empty_inbox", f"no message in {inbox} to ring for")
            path = os.path.join(inbox, f"{n}.md")
        else:
            for n in range(n + 1, n + 1000):
                path = os.path.join(inbox, f"{n}.md")
                try:
                    with open(path, "x", encoding="utf-8") as f:
                        f.write(text if text.endswith("\n") else text + "\n")
                    break
                except FileExistsError:
                    continue
        try:
            self.send(name, DOORBELL.format(path=path), timeout_s=timeout_s)
        except Refused as e:
            return {"n": n, "path": path, "rung": False, "queued": True, "reason": f"{e.code}: {e}"}
        return {"n": n, "path": path, "rung": True, "queued": False}
