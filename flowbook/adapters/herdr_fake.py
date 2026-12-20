"""A fake Herdr server for tests: answers the socket methods the Herdr adapter uses, from memory.

Use it as the adapter's transport: HerdrBackend(FakeHerdr()). Replies follow the shapes recorded in
the T02 spike (Herdr 0.9.0, protocol 22). Test hooks change the world the way a real session can:
show_dialog, stale_idle, kill, hang, die_on_next_prompt, set_dirty, drop, restore, restart.
`events` holds the release events a watcher would have seen (`pane_agent_detected`, released).

Event streams (T28): subscribe() gives a FakeStream. As in T02, status events reach only the panes
named at subscribe time, agent-detected events (start and release) reach every stream, and a drop
ends every stream with no closing event. A stream with nothing queued calls `waiter(timeout, until)`
(a test's fake clock, which stops early once until() is true), then answers what came, or None.

It also copies one measured defect (T02, reused-pane section): in a pane whose last agent was
killed, a dialog reads "idle" and the Enter of a prompt approves it (counted in `approved`).
"""

from flowbook.adapters.herdr import HerdrError, Unreachable

PROMPT_LINE = "❯ "
SCREENS = {
    "permission": "⏺ Bash(touch probe.txt)\n\n Bash command\n touch probe.txt\n\n Do you want to proceed?\n"
                  " ❯ 1. Yes\n   2. No\n\n Esc to cancel · Tab to amend",
    "survey": " ☐ Colour\n\nPick a colour:\n\n❯ 1. Red\n  2. Blue\n\nEnter to select · ↑/↓ to navigate · Esc to cancel",
    "trust": " Quick safety check: Is this a project you created or one you trust?\n\n ❯ No, exit\n"
             "   Yes, I trust this folder and its repository\n\n enter to confirm · esc to cancel",
}


class FakeHerdr:
    def __init__(self, protocol=22, trusted=("/",)):
        self.protocol = protocol
        self.trusted = list(trusted)       # path prefixes Claude trusts
        self.calls = []                    # (method, params) of every call
        self.down = False
        self.seq = 0
        self.n_ws = self.n_pane = 0
        self.workspaces, self.panes, self.agents, self.worktrees = {}, {}, {}, {}
        self.branches = set()
        self.approved = 0                  # dialogs approved by a stray Enter (must stay 0)
        self.outcome = {}                  # agent name -> next prompt outcome
        self.shell_slow = 0                # agent.start calls refused per new pane: shell not up yet
        self.screen_reply = None           # "missing": no text key; "blank": empty text
        self.events = []                   # release events, in the shape of T02 round2/events.jsonl
        self.streams = []                  # every FakeStream made by subscribe
        self.calls_subscribed = []         # the subscription list of each subscribe call
        self.waiter = None                 # waiter(timeout, until): a test's fake clock
        self.delay = 0                     # seconds every call takes (on the waiter's clock)
        self.timeout_s = 30                # as SocketTransport: the limit of a call without its own

    # -- transport -----------------------------------------------------------------------------
    def call(self, method, params=None, timeout=None):
        params = params or {}
        if self.down:
            raise Unreachable("connection refused (fake server down)")
        self._slow(method, timeout or self.timeout_s)
        self.calls.append((method, params))
        handler = getattr(self, "m_" + method.replace(".", "_"), None)
        if handler is None:
            raise HerdrError("unknown_method", method)
        return handler(**params)

    def methods(self):
        return [m for m, _ in self.calls]

    def _slow(self, method, limit):
        """Let a slow call take its time; it ends at its limit, as a socket timeout does."""
        if self.delay and self.waiter:
            self.waiter(min(self.delay, limit), None)
            if self.delay >= limit:
                raise Unreachable(f"{method}: timed out (fake server slow)")

    def subscribe(self, subscriptions, timeout_s=10):
        """events.subscribe on its own connection; the reply is a stream, not one answer."""
        if self.down:
            raise Unreachable("connection refused (fake server down)")
        self._slow("events.subscribe", timeout_s)
        self.calls.append(("events.subscribe", {"subscriptions": subscriptions}))
        self.calls_subscribed.append(list(subscriptions))
        stream = FakeStream(self, subscriptions)
        self.streams.append(stream)
        return stream

    def _emit(self, event, data):
        for stream in self.streams:
            stream.offer(event, data)

    # -- helpers -------------------------------------------------------------------------------
    def _tick(self):
        self.seq += 1
        return self.seq

    def _new_ws(self, cwd, label=None, env=None):
        self.n_ws += 1
        ws = f"w{self.n_ws}"
        self.workspaces[ws] = {"cwd": cwd, "label": label, "panes": []}
        return ws, self._new_pane(ws, cwd, env or {})

    def _new_pane(self, ws, cwd, env):
        self.n_pane += 1
        pid = f"{ws}:p{self.n_pane}"
        self.panes[pid] = {"ws": ws, "cwd": cwd, "env": dict(env), "screen": "% ", "agent": None,
                           "had_agent": False, "killed": False, "busy": self.shell_slow}
        self.workspaces[ws]["panes"].append(pid)
        return pid

    def _agent(self, target):
        if target not in self.agents:
            raise HerdrError("agent_not_found", f"agent target {target} not found")
        return self.agents[target]

    def _info(self, name):
        a = self.agents[name]
        return {"agent": "claude", "name": name, "agent_status": a["status"], "pane_id": a["pane"],
                "launch_pending": a.get("pending", False), "cwd": self.panes[a["pane"]]["cwd"],
                "workspace_id": self.panes[a["pane"]]["ws"], "state_change_seq": a["seq"]}

    def _set(self, name, status, screen=None):
        a = self.agents[name]
        a["status"], a["seq"] = status, self._tick()
        self._emit("pane.agent_status_changed", {"agent": "claude", "agent_status": status,
                                                 "pane_id": a["pane"]})
        if screen is not None:
            self.panes[a["pane"]]["screen"] = screen

    def _gone(self, name, killed, event=True):
        pane_id = self.agents.pop(name)["pane"]
        pane = self.panes[pane_id]
        pane["agent"], pane["killed"] = None, killed
        if event:                          # exit and kill give the same event (T02 note 7)
            gone = {"agent": "claude", "pane_id": pane_id, "released": True, "final_status": "idle"}
            self.events.append({"event": "pane_agent_detected", "data": dict(
                gone, type="pane_agent_detected", workspace_id=pane["ws"])})
            self._emit("pane_agent_detected", gone)
            self._emit("pane.agent_status_changed", {"agent_status": "unknown", "pane_id": pane_id})
        pane["screen"] += "\nzsh: killed     claude\n% " if killed else "\n% "

    # -- test hooks ----------------------------------------------------------------------------
    def show_dialog(self, name, kind="permission"):
        pane = self.panes[self.agents[name]["pane"]]
        self._set(name, "idle" if pane["killed_before"] else "blocked", SCREENS[kind])

    def stale_idle(self, name, kind="permission"):
        """A dialog on screen while Herdr reads idle (the T02 reused-pane defect)."""
        self._set(name, "idle", SCREENS[kind])

    def kill(self, name):
        self._gone(name, killed=True)

    def hang(self, name):
        self.agents[name]["hung"] = True
        self._set(name, "working", "✻ Working… (esc to interrupt)")

    def die_on_next_prompt(self, name):
        self.outcome[name] = "die"

    def die_on_next_wait(self, name):
        self.outcome[name] = "die_wait"

    def ignore_exit(self, name):
        """The agent stays after /exit (for example a stuck slash command)."""
        self.agents[name]["ignore_exit"] = True

    def set_state(self, name, status):
        """Herdr's state changes; the screen does not (no known dialog text)."""
        self._set(name, status)

    def set_dirty(self, path, dirty=True):
        self.worktrees[path]["dirty"] = dirty

    def drop(self):
        self.down = True
        self._end_streams()

    def _end_streams(self):
        for stream in self.streams:
            stream.ended = True

    def restore(self):
        self.down = False

    def restart(self):
        """A server restart: layout and ids come back, agents do not (T02). Streams end, and no
        release event is sent: the server is down when its agents die."""
        self._end_streams()
        for name in list(self.agents):
            self._gone(name, killed=False, event=False)

    # -- socket methods ------------------------------------------------------------------------
    def m_ping(self):
        return {"type": "pong", "version": "0.9.0", "protocol": self.protocol}

    def m_worktree_create(self, workspace_id=None, branch=None, base=None, path=None, label=None,
                          focus=False, cwd=None):
        if path in self.worktrees:
            raise HerdrError("worktree_exists", path)
        ws, pane = self._new_ws(path, label)
        self.worktrees[path] = {"branch": branch, "base": base, "dirty": False, "ws": ws}
        self.branches.add(branch)
        return {"type": "worktree_created", "workspace": {"workspace_id": ws},
                "root_pane": {"pane_id": pane, "workspace_id": ws, "cwd": path}}

    def m_worktree_list(self, cwd=None, workspace_id=None, trust_repository=False):
        return {"type": "worktree_list", "source": cwd or workspace_id, "worktrees": [
            {"path": p, "branch": w["branch"], "open_workspace_id": w["ws"], "is_bare": False,
             "is_detached": False, "is_prunable": False, "is_linked_worktree": True, "label": p}
            for p, w in sorted(self.worktrees.items())]}

    def m_session_snapshot(self):
        """The shape of `api snapshot` (T02 raw/api-snapshot.json), the keys flowbook reads."""
        return {"snapshot": {
            "version": "0.9.0", "protocol": self.protocol,
            "agents": [self._info(n) for n in self.agents],
            "workspaces": [{"workspace_id": ws, "label": w["label"],
                            "worktree": {"checkout_path": w["cwd"]}}
                           for ws, w in self.workspaces.items()],
            "panes": [dict({"pane_id": pid, "workspace_id": p["ws"], "cwd": p["cwd"],
                            "agent_status": self.agents[p["agent"]]["status"] if p["agent"]
                            else "unknown"}, **({"agent": "claude"} if p["agent"] else {}))
                      for pid, p in self.panes.items()]}}

    def m_worktree_remove(self, workspace_id, force=False):
        path = next((p for p, w in self.worktrees.items() if w["ws"] == workspace_id), None)
        if path is None:
            raise HerdrError("workspace_not_found", workspace_id)
        if self.worktrees[path]["dirty"] and not force:
            raise HerdrError("dirty_worktree_requires_force",
                             f"fatal: '{path}' contains modified or untracked files, use --force")
        del self.worktrees[path]
        for pid in self.workspaces.pop(workspace_id)["panes"]:
            self.panes.pop(pid, None)
        return {"type": "worktree_removed", "forced": force, "path": path, "workspace_id": workspace_id}

    def m_workspace_create(self, cwd=None, env=None, label=None, focus=False):
        ws, pane = self._new_ws(cwd, label, env)
        return {"type": "workspace_created", "workspace": {"workspace_id": ws},
                "root_pane": {"pane_id": pane, "workspace_id": ws}}

    def m_pane_split(self, direction, target_pane_id=None, workspace_id=None, cwd=None, env=None,
                     focus=False, ratio=None):
        ws = workspace_id or self.panes[target_pane_id]["ws"]
        if ws not in self.workspaces:
            raise HerdrError("workspace_not_found", ws)
        pid = self._new_pane(ws, cwd or self.workspaces[ws]["cwd"], env)
        return {"type": "pane_info", "pane": {"pane_id": pid, "workspace_id": ws}}

    def m_pane_close(self, pane_id):
        pane = self.panes.pop(pane_id, None)
        if pane is None:
            raise HerdrError("pane_not_found", pane_id)
        ws = self.workspaces[pane["ws"]]
        ws["panes"].remove(pane_id)
        if not ws["panes"]:                # the last pane closes its workspace (T14 live)
            del self.workspaces[pane["ws"]]
            for w in self.worktrees.values():
                w["ws"] = None if w["ws"] == pane["ws"] else w["ws"]
        if pane["agent"]:
            self.agents.pop(pane["agent"], None)
        return {"type": "ok"}

    def m_pane_process_info(self, pane_id=None):
        pane = self.panes.get(pane_id)
        if pane is None:
            raise HerdrError("pane_not_found", str(pane_id))
        fg = pane.get("foreground") or ("claude" if pane["agent"] else None)
        return {"type": "pane_process_info", "process_info": {
            "pane_id": pane_id, "shell_pid": 100, "foreground_process_group_id": 200 if fg else 100,
            "foreground_processes": [{"argv0": fg or "zsh", "pid": 200 if fg else 100,
                                      "cwd": pane["cwd"]}]}}

    def m_pane_read(self, pane_id, source, lines=None, format="text", strip_ansi=True):
        return {"type": "pane_read", "read": {"pane_id": pane_id, "text": self.panes[pane_id]["screen"]}}

    def m_agent_start(self, name, kind, pane_id, args=None, timeout_ms=None):
        if name in self.agents:
            raise HerdrError("agent_name_in_use", name)
        pane = self.panes[pane_id]
        if pane["busy"]:
            pane["busy"] -= 1
            raise HerdrError("agent_pane_busy", f"agent target pane {pane_id} is not an available shell")
        if pane["agent"]:
            raise HerdrError("agent_pane_busy", f"agent target pane {pane_id} is not an available shell")
        pane["killed_before"] = pane["killed"]
        pane["had_agent"], pane["agent"] = True, name
        self.agents[name] = {"pane": pane_id, "status": "idle", "seq": 0, "kind": kind,
                             "args": list(args or []), "env": dict(pane["env"]), "hung": False}
        started = dict(self._info(name), agent_status="unknown", launch_pending=True)
        self._emit("pane_agent_detected", {"agent": "claude", "pane_id": pane_id})
        if not any(pane["cwd"].startswith(t) for t in self.trusted):   # answers at once (T14 live)
            self.agents[name]["pending"] = True
            self._set(name, "blocked", SCREENS["trust"])
        else:
            self._set(name, "idle", PROMPT_LINE)
        return {"type": "agent_started", "agent": started, "argv": [kind] + list(args or [])}

    def m_agent_get(self, target):
        self._agent(target)
        return {"type": "agent_info", "agent": self._info(target)}

    def m_agent_list(self):
        return {"type": "agent_list", "agents": [self._info(n) for n in self.agents]}

    def m_agent_read(self, target, source, lines=None, format="text", strip_ansi=True):
        a = self._agent(target)
        if self.screen_reply == "missing":
            return {"type": "agent_read", "read": {"source": source}}
        text = "  \n" if self.screen_reply == "blank" else self.panes[a["pane"]]["screen"]
        return {"type": "agent_read", "read": {"text": text}}

    def m_agent_send_keys(self, target, keys):
        a = self._agent(target)
        screen = self.panes[a["pane"]]["screen"]
        if "enter" in keys and "esc to cancel" in screen.lower():
            a.pop("pending", None)
            self.approved += 1
        if "ctrl+c" in keys and a["hung"]:
            a["hung"] = False
            self._set(target, "idle", screen + "\n⎿ Interrupted\n" + PROMPT_LINE)
        return {"type": "ok"}

    def m_agent_wait(self, target, until=None, timeout_ms=None):
        a = self._agent(target)
        if self.outcome.get(target) == "die_wait":     # a release reads as a turn end (T02 note 7)
            del self.outcome[target]
            info = dict(self._info(target), agent_status="done")
            self._gone(target, killed=True)
            return {"type": "agent_info", "agent": info}
        if until and a["status"] not in until:
            raise HerdrError("timeout", "timed out waiting for agent status")
        return {"type": "agent_info", "agent": self._info(target)}

    def m_agent_prompt(self, target, text, wait=None):
        a = self._agent(target)
        pane = self.panes[a["pane"]]
        if a["status"] == "blocked":
            raise HerdrError("agent_blocked", f"agent {target} is blocked and requires interactive input")
        if "esc to cancel" in pane["screen"].lower():
            self.approved += 1             # the prompt's Enter answers the unseen dialog
        if text == "/exit" and not a["hung"] and not a.get("ignore_exit"):
            self._gone(target, killed=False)
            raise HerdrError("agent_not_running", "agent is no longer running in the target pane")
        if a["hung"] or a.get("ignore_exit"):
            raise HerdrError("timeout", "timed out waiting for agent status")
        if self.outcome.pop(target, None) == "die":   # Herdr answers done, then the agent is gone
            info = dict(self._info(target), agent_status="done")
            self._gone(target, killed=True)
            return {"type": "agent_prompted", "agent": info}
        self._set(target, "done", pane["screen"] + f"\n❯ {text}\n\n⏺ ok\n\n" + PROMPT_LINE)
        return {"type": "agent_prompted", "agent": self._info(target)}


class FakeStream:
    def __init__(self, fake, subscriptions):
        self.fake = fake
        self.types = {s.get("type") for s in subscriptions}
        self.panes = {s.get("pane_id") for s in subscriptions if s.get("pane_id")}
        self.queue, self.sent = [], []     # waiting to be read; everything ever queued
        self.ended = self.closed = False

    def offer(self, event, data):
        if self.ended or self.closed:
            return
        if event == "pane.agent_status_changed" and data["pane_id"] not in self.panes:
            return                         # a pane made after the subscription (T02 note 6)
        if event == "pane_agent_detected" and "pane.agent_detected" not in self.types:
            return
        msg = {"event": event, "data": dict(data)}
        self.queue.append(msg)
        self.sent.append(msg)

    def next(self, timeout_s):
        if not self.queue and not self.ended and self.fake.waiter:
            self.fake.waiter(timeout_s, lambda: bool(self.queue) or self.ended)
        if self.queue:
            return self.queue.pop(0)
        if self.ended:
            raise Unreachable("event stream ended (fake server down)")
        return None

    def close(self):
        self.closed = True
