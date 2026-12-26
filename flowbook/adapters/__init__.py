"""Backend adapters: where agent sessions run.

A backend adapter starts worker sessions in their own worktrees and talks to them. Every backend
offers the same named operations, so the manager and the watcher never depend on one backend:

  check            the backend is reachable and its protocol is supported
  spawn            a new session in a new pane of a worktree; sets FLOWBOOK_ACTOR and FLOWBOOK_AGENT;
                   never without Flowbook's hook settings, its only settings, from their own
                   input, checked against the builder and the project config, written by the
                   adapter to a settings file (decisions M2-10, M2-14); no argument takes
                   free-form settings or a settings path
  send             one prompt (text), only when the turn has ended and no dialog shows; never
                   text that starts with ! (Claude would run it as a shell command)
  control          one control key (interrupt or escape), separate from text
  wait             wait for a state
  read             the visible screen, with the dialog it shows (if any)
  status           the state of a session, or "gone"
  stop             end an idle session and close its pane; never kills
  close_pane       close the pane of a session that is gone (a bare shell only)
  remove_worktree  remove a clean worktree; the branch stays; a dirty one needs a human
  steer            write a numbered message to the task's inbox and ring a one-line doorbell;
                   queued while the session is busy, rung later

A backend may also offer, as a module function, a read-only view for `flowbook check --live`:

  live_view        agents (name, state, pane, workspace, path), open worktrees per repo, and the
                   panes whose agent left (from recorded events); calls nothing that changes state

A backend keeps its read calls (live_view and the watcher's) in one read module with one list of
allowed methods. The watcher (watch.py, run as `python3 -m flowbook.adapters.watch`) uses read
operations only:
  agents           every agent the backend knows, with its state and change counter
  read             as above
  subscribe        an event stream: agents found or released, state changes of given panes

Each adapter also has a CAPABILITIES dict: what it can and cannot do, each entry marked tested or
not. Input checks (names, model, native args, prompt text, task ids) are in guards.py.
Agent states are: working, idle, done, agent_waiting_input (a dialog waits for a person),
unknown, and gone.
"""


class Unavailable(Exception):
    """The backend cannot be reached or read. The message is one line, for a person."""
