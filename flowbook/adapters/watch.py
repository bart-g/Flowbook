"""The zero-token watcher (T28): wait for worker agents, wake the manager for one reason, exit.

    python3 -m flowbook.adapters.watch --prefix fb- [--agent NAME[:PANE]]
        [--seen NAME:SEQ:SCREEN:PANE] [--since NAME:SEQ:TIME:PANE] [--session NAME | --socket PATH]
        [--idle-s 300] [--poll-s 30] [--background-s 1800] [--down-s 120] [--max-s 540]

One shot: it prints one JSON line and exits; the manager runs it again after each wake. It calls no
model and sends nothing to any pane: it lists agents, reads screens and listens to events.

Reasons (the wakes, exit 0):
  gate      a worker's turn ended at a gate (its report says STATUS: waiting, GATE:, or the CLI
            printed "gate requested:")
  question  a worker waits for a person: a dialog (permission, survey, trust, other) or its report
            says STATUS: blocked
  idle      a worker's turn ended and nothing happened for --idle-s (its screen class says why:
            idle, unknown, or background when a background command ran longer than --background-s)
  crash     a watched agent is gone (exit and crash look the same), runs in another pane now, was
            named but not running at the start, or the server was unreachable for --down-s
Between two runs nobody watches, and a run remembers nothing. So every outcome carries `next`: the
--agent, --seen and --since arguments of the next run. --agent names an agent that must still be there (in
that pane), so one that died between two runs is a crash. --seen does the same for a gate or
question already reported: it wakes again only when its change counter (seq), its screen class or
its pane differs, so a gate that waits for hours does not hide the other workers. --since carries
the time (Unix seconds) a background wait was first seen, so --background-s counts over many runs.
Other outcomes: limit (exit 1): --max-s ran out with nothing to report; run it again.
                error (exit 2): bad arguments, or a backend that cannot be used.

How it waits (T02, G1 decision 6): events are the wake signal and a token-free poll runs under them:
at the start, on every reconnect, after every event and every --poll-s. The poll finds agents in
panes made after the subscription (and subscribes again), changes lost while the connection was
down, and agents gone. Herdr's idle and done only mean "the turn ended", so on every turn end and
on every dialog state the watcher reads the screen and classifies it (classify below).
"""

import argparse
import json
import re
import shlex
import signal
import sys
import time

from flowbook.adapters.guards import DIALOG_TAIL, NAME_RE, classify_screen
from flowbook.adapters.herdr import (HerdrBackend, HerdrError, SocketTransport, Unreachable,
                                     socket_path)
from flowbook.adapters.herdr_events import CALL_S, CONNECT_S, HerdrEvents

WAKES = ("gate", "question", "idle", "crash")
MAX_SECONDS = 86400
GRACE_S = 5                        # main ends a run that is this much past --max-s
EXIT = {"gate": 0, "question": 0, "idle": 0, "crash": 0, "limit": 1, "error": 2}
CLASSES = ("permission", "survey", "trust", "dialog", "working", "background", "gate", "question",
           "idle", "unknown")
DIALOGS = ("permission", "survey", "trust", "dialog")
TURN_ENDED = ("idle", "done")
WAITING = "agent_waiting_input"
BOX_ZONE = 8                       # the input box is judged in the last lines only
WORKING_RE = re.compile(r"esc to interrupt", re.I)
# "1 shell still running" on the turn line; "· 1 shell · ↓ to manage" in the footer (T02 bg-*).
# "Running in the background" is not used: it stays in the scroll-back after the job ends.
BACKGROUND_RE = re.compile(r"\b\d+ (?:shells?|background tasks?)(?: still running| ·)", re.I)
OUTPUT = "⏺"                       # Claude marks each block of its output with this bullet
STATUS_RE = re.compile(r"^\s*(?:⏺\s*)?STATUS:\s*([A-Za-z]*)", re.I)
STATUSES = ("working", "waiting", "blocked", "done")   # the worker report (skills/worker/SKILL.md)
GATE_RE = re.compile(r"^\s*(?:⏺\s*)?GATE:", re.I)
CLI_GATE = "; gate requested: "   # printed by flowbook stage done (verbs/stage.py)


def _is_rule(line):
    return line.lstrip().startswith("──")


def _input_box(lines):
    """Index of Claude's input line (between two rule lines) near the bottom, else None."""
    for i in range(len(lines) - 2, max(len(lines) - BOX_ZONE, 1) - 1, -1):
        if lines[i].lstrip().startswith("❯") and _is_rule(lines[i - 1]) and _is_rule(lines[i + 1]):
            return i
    return None


def classify(text):
    """What the screen shows, as one of CLASSES. A screen it cannot place is "unknown"."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return "unknown"
    dialog = classify_screen(text)
    if dialog:
        return "dialog" if dialog == "other" else dialog
    bottom = "\n".join(lines[-DIALOG_TAIL:])
    if WORKING_RE.search(bottom):
        return "working"
    if BACKGROUND_RE.search(bottom):
        return "background"
    box = _input_box(lines)
    if box is None:
        return "unknown"
    top = box - 1                  # the last turn: the agent's output after the last prompt
    start = next((i + 1 for i in range(top - 1, -1, -1) if lines[i].lstrip().startswith("❯")), 0)
    start = next((i for i in range(start, top) if lines[i].lstrip().startswith(OUTPUT)), top)
    turn = lines[start:top]
    last = next((i for i in range(len(turn) - 1, -1, -1) if turn[i].lstrip().startswith(OUTPUT)), 0)
    report = turn[last:]           # the final block: tool output above it may quote old reports
    status = [m.group(1).lower() for m in map(STATUS_RE.match, report) if m]
    if (any(GATE_RE.match(ln) for ln in report) or status[-1:] == ["waiting"]
            or any(CLI_GATE in ln for ln in turn)):
        return "gate"
    if status[-1:] == ["blocked"]:
        return "question"
    if status and status[-1] not in STATUSES:
        return "unknown"           # a report it cannot read is not a plain turn end
    return "idle"


DETAIL = {
    "gate": "the turn ended at a gate; the human answers it, then run the watcher again",
    "question": "the agent waits for a person: read its screen and the task's questions",
    "idle": "the turn ended and nothing happened since; read the screen and the task status",
    "background": "a background command has run too long; read the screen",
    "gone": "the agent is gone: it exited, crashed or was killed (they look the same)",
    "moved": "the agent now runs in another pane: its earlier session ended",
    "missing": "the agent was named but was not running when the watch started",
}


class _Late(Exception):
    """The alarm of main(): not an OSError or HerdrError, so nothing on the way retries it."""


class Watcher:
    """One watch. run() returns the outcome dict; it never writes to a pane.

    agents: name -> pane (or None), each expected to be there. seen: name -> (seq, screen, pane).
    since: name -> (seq, Unix time its background wait was first seen, pane).
    """

    def __init__(self, ops, agents=None, prefixes=(), idle_s=300.0, poll_s=30.0, background_s=1800.0,
                 down_s=120.0, max_s=540.0, retry_s=1.0, seen=None, since=None,
                 clock=time.monotonic, sleep=time.sleep, wall=time.time):
        self.seen = dict(seen or {})   # already reported to the manager
        self.since = dict(since or {})
        expected = dict(agents or {})
        expected.update({n: m[2] for d in (self.seen, self.since) for n, m in d.items()})
        if not expected and not prefixes:
            raise ValueError("name at least one agent or prefix to watch")
        self.ops, self.names, self.prefixes = ops, set(expected), tuple(prefixes)
        self.poll_s = poll_s
        self.limits = {"idle": idle_s, "unknown": idle_s, "background": background_s}
        self.down_s, self.max_s, self.retry_s = down_s, max_s, min(retry_s, down_s)
        self.clock, self.sleep, self.wall = clock, sleep, wall
        # What is known of each agent; due is when judge wants to look again (None: no such time).
        self.known = {n: self.fresh(pane) for n, pane in expected.items()}
        self.started = clock()

    @staticmethod
    def fresh(pane):
        return {"pane": pane, "seq": None, "screen": None, "since": 0, "due": None}

    def wanted(self, name):
        return bool(name) and (name in self.names or name.startswith(self.prefixes))

    def outcome(self, reason, agent=None, state=None, screen=None, detail=None, seq=None):
        return {"reason": reason, "agent": agent, "state": state, "screen": screen, "seq": seq,
                "detail": detail or DETAIL.get(reason, ""), "next": self.next_args(),
                "waited_s": round(self.clock() - self.started, 1)}

    def limit(self):
        return self.outcome("limit", detail=f"nothing to report in {self.max_s:g} s; "
                                            "run the watcher again")

    def next_args(self):
        """The agents the next run must expect. An old mark is harmless: its seq no longer matches."""
        args = []
        for name, k in sorted(self.known.items()):
            for flag, marks in (("--seen", self.seen), ("--since", self.since)):
                if name in marks:
                    args += [flag, ":".join(map(str, (name, *marks[name])))]
            if name not in self.seen and name not in self.since:
                args += ["--agent", f"{name}:{k['pane']}" if k["pane"] else name]
        return shlex.join(args)

    def left(self, most):
        """The time a call may take: never past the end of the run."""
        return max(min(most, self.started + self.max_s - self.clock()), 0.01)

    def run(self):
        self.started = self.clock()
        deadline = self.started + self.max_s
        stream, subscribed, down_since = None, set(), None
        try:
            while True:
                now = self.clock()
                if now >= deadline:
                    return self.limit()
                try:
                    wake = None
                    if stream is None:             # poll first: subscribe only to panes that exist
                        wake = self.poll()
                        if not wake:
                            subscribed = self.panes()
                            stream = self.ops.subscribe(subscribed, self.left(CONNECT_S))
                    wake = wake or self.poll()
                    down_since = None
                except HerdrError as e:            # Unreachable, or a passing server error
                    stream = self.close(stream)
                    down_since = now if down_since is None else down_since
                    if now - down_since >= self.down_s:
                        return self.outcome("crash", state="unreachable", detail=(
                            f"the backend was unreachable for {now - down_since:.0f} s ({e}); "
                            "agents do not survive a server stop: check every task"))
                    self.sleep(self.left(self.retry_s))
                    continue
                if wake:
                    return wake
                if self.panes() - subscribed:          # a new pane: subscribe again, poll again
                    stream = self.close(stream)
                    continue
                try:
                    stream.next(self.timeout(self.clock(), deadline))
                except Unreachable:
                    stream = self.close(stream)
        finally:
            self.close(stream)

    def panes(self):
        return {k["pane"] for k in self.known.values() if k["pane"]}

    @staticmethod
    def close(stream):
        if stream is not None:
            stream.close()
        return None

    def timeout(self, now, deadline):
        """Wait for an event until the next poll, the next idle limit or the deadline."""
        due = [now + self.poll_s, deadline] + [k["due"] for k in self.known.values() if k["due"]]
        return max(min(due) - now, 0.01)

    def poll(self):
        """One token-free look at every watched agent. Returns an outcome to wake with, or None."""
        views = {v["name"]: v for v in self.ops.agents(self.left(CALL_S))
                 if self.wanted(v.get("name"))}
        for name, v in views.items():      # all of them, before any wake: `next` must name them
            k = self.known.setdefault(name, self.fresh(v["pane"]))
            k["pane"] = k["pane"] or v["pane"]
        for name, k in sorted(self.known.items()):
            v = views.get(name)
            if v is None:                  # reported once: `next` no longer expects it
                del self.known[name]
                self.forget(name)
                return self.outcome("crash", name, "gone", seq=k["seq"],
                                    detail=DETAIL["gone" if k["pane"] else "missing"])
            if v["pane"] != k["pane"]:     # `next` expects it in its new pane
                k["pane"] = v["pane"]
                self.forget(name)
                return self.outcome("crash", name, v["state"], seq=v.get("seq"),
                                    detail=DETAIL["moved"])
        for name, v in sorted(views.items()):
            wake = self.judge(name, v)
            if wake:
                return wake
        return None

    def forget(self, name):
        self.seen.pop(name, None)
        self.since.pop(name, None)

    def judge(self, name, v):
        k, state = self.known[name], v["state"]
        screen = None if state == "working" else self.screen(name)   # a dialog can hide in unknown
        now = self.clock()
        if v.get("seq") != k["seq"] or screen != k["screen"]:
            k["seq"], k["screen"], k["since"] = v.get("seq"), screen, now
            if screen == "background" and k["seq"] is not None:    # its clock spans the runs
                if self.since.get(name, (None,))[0] != k["seq"]:
                    self.since[name] = (k["seq"], int(self.wall()) + 1, k["pane"])
                k["since"] = now - max(self.wall() - self.since[name][1], 0)
        k["due"] = None
        mark = (k["seq"], screen, k["pane"])
        if self.seen.get(name) == mark:
            return None            # already reported, nothing changed since (only a crash wakes)
        ended = state in TURN_ENDED
        if state == WAITING or screen in DIALOGS or (ended and screen == "question"):
            reason = "question"
        elif ended and screen == "gate":
            reason = "gate"
        elif ended and screen in self.limits:
            reason, k["due"] = "idle", k["since"] + self.limits[screen]
            if now < k["due"]:
                return None
        else:
            if ended and screen == "working":
                k["due"] = now + 2     # the turn ended but the screen is still drawing
            return None
        if (reason != "idle" or screen == "background") and k["seq"] is not None:
            self.forget(name)
            self.seen[name] = mark     # reported: quiet in the next runs until it changes
        detail = DETAIL["background" if screen == "background" else reason]
        return self.outcome(reason, name, state, screen, detail, k["seq"])

    def screen(self, name):
        try:
            return classify(self.ops.read(name, self.left(CALL_S)).get("text"))
        except Unreachable:
            raise
        except HerdrError:
            return "unknown"       # for example agent_not_found: the next poll sees it gone


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _positive(text):
    value = float(text)
    if not 0 < value <= MAX_SECONDS:
        raise argparse.ArgumentTypeError(f"{text} must be more than 0 and at most {MAX_SECONDS}")
    return value


def _mark(text, what="SCREEN", valid=CLASSES.__contains__, kind=str):
    name, seq, value, pane = (text.split(":", 3) + [""] * 3)[:4]      # a pane id has a colon too
    if not (NAME_RE.fullmatch(name) and seq.isdecimal() and valid(value) and pane):
        raise argparse.ArgumentTypeError(f"{text!r} must be NAME:SEQ:{what}:PANE, from `next`")
    return name, (int(seq), kind(value), pane)


def _since(text):
    return _mark(text, "TIME", str.isdecimal, int)


def _agent(text):
    name, colon, pane = text.partition(":")
    if colon and not pane:
        raise argparse.ArgumentTypeError(f"{text!r} must be NAME or NAME:PANE")
    return _name(name), pane or None


def _name(text):
    if not NAME_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"agent name {text!r} must match {NAME_RE.pattern}")
    return text


def parser():
    p = _Parser(prog="python3 -m flowbook.adapters.watch",
                description="Wait for worker agents; print one JSON line with the reason; exit.")
    p.add_argument("--agent", action="append", default=[], type=_agent,
                   help="NAME or NAME:PANE: an agent that must be there; gone is a crash")
    p.add_argument("--prefix", action="append", default=[], type=_name,
                   help="watch every agent whose name starts with this, also ones started later")
    p.add_argument("--seen", action="append", default=[], type=_mark,
                   help="NAME:SEQ:SCREEN:PANE from the `next` of an earlier run: as --agent, but "
                        "no new wake until it changes")
    p.add_argument("--since", action="append", default=[], type=_since,
                   help="NAME:SEQ:TIME:PANE, also from `next`: when its background wait began")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--session", type=_name, help="a named Herdr session (its socket)")
    where.add_argument("--socket", help="the Herdr socket path")
    for flag, default, what in (("--idle-s", 300, "a turn end with no gate or question wakes "
                                                  "after this long"),
                                ("--poll-s", 30, "seconds between polls"),
                                ("--background-s", 1800, "a background command wakes after this"),
                                ("--down-s", 120, "an unreachable server is a crash after this"),
                                ("--max-s", 540, "give up with 'limit' after this")):
        p.add_argument(flag, type=_positive, default=float(default), help=what)
    return p


def _alarm(signum, frame):
    raise _Late("the run is past --max-s")


def main(argv=None):
    watcher = None
    try:
        a = parser().parse_args(argv)
        backend = HerdrBackend(SocketTransport(a.socket or socket_path(a.session)))
        watcher = Watcher(HerdrEvents(backend), dict(a.agent), a.prefix, a.idle_s, a.poll_s,
                          a.background_s, a.down_s, a.max_s, seen=dict(a.seen), since=dict(a.since))
        # Each call is bounded by the time left, but a server that trickles bytes restarts a socket
        # timeout with each one. The alarm ends such a run, so the line is always printed in time.
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, a.max_s + GRACE_S)
        try:
            out = watcher.run()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    except _Late:
        out = watcher.limit()
    except (Exception, KeyboardInterrupt) as e:    # every failure is one parseable line
        out = {"reason": "error", "agent": None, "state": None, "screen": None, "seq": None,
               "detail": f"{type(e).__name__}: {e}", "waited_s": 0,
               "next": watcher.next_args() if watcher else None}
    print(json.dumps(out, sort_keys=True), flush=True)
    return EXIT[out["reason"]]


if __name__ == "__main__":
    sys.exit(main())
