# The watcher: how the manager waits

The watcher waits for worker agents without using model tokens. It is one-shot: it waits, prints
one JSON line with one reason, and exits. The manager reads the line, acts, and runs it again. It
never calls a model and never sends text or keys to a pane. Code: `flowbook/adapters/watch.py`,
`flowbook/adapters/herdr_read.py` (every read call to Herdr, one list of allowed methods).

## How the manager skill (T13) calls it

    python3 -m flowbook.adapters.watch --prefix <worker-name-prefix> [--agent <name>[:<pane>] ...]
        [--seen <name>:<seq>:<screen>:<pane> ...] [--since <name>:<seq>:<time>:<pane> ...]
        [--session <herdr-session> | --socket <path>]
        [--idle-s 300] [--poll-s 30] [--background-s 1800] [--down-s 120] [--max-s 540]

- Watch the workers only. `--prefix` (for example `fb-`) finds every worker that is running, also
  ones started later. It cannot know about a worker that died before the run started. So also name
  each worker you believe is running with `--agent`: if it is not there, that is a `crash`. Never watch the manager's own agent: it is working while it waits.
- Without `--session` or `--socket` it reads the environment variable `HERDR_SOCKET_PATH`, and
  without that uses `~/.config/herdr/herdr.sock`. Herdr sets the variable in every pane, so the
  watcher uses the server the manager itself runs in, where its workers are. This is safe for the
  sessions there because the watcher only reads: it calls `ping`, `agent.list`, `agent.read` and
  `events.subscribe`, and never sends text or keys (tests check this). It reads the screens only of
  agents that match `--prefix`, `--agent`, `--seen` or `--since`. A test or a probe must still pass
  `--socket`, or set the variable to a path that does not exist, so it does not watch a live server.
- Run it in the foreground of a Bash tool call with `timeout: 600000` (Claude Code allows at most
  600 s; the default `--max-s` of 540 s stays under it). A longer wait is several runs: `limit`
  means "run it again".
- **On every run after the first, also after `limit`, pass the `next` text of the last output**
  with the same `--prefix`. It replaces the earlier `--agent`, `--seen` and `--since` arguments:

      python3 -m flowbook.adapters.watch --prefix fb- --seen fb-a:12:gate:w1:p1 --agent fb-b:w2:p2

  A run remembers nothing, so `next` carries what the next one must know. `--agent` names a worker
  that must still be there, in that pane: one that died between two runs is a `crash`. `--seen` is
  the same for a gate, a question or a hanging background command already reported: it stays quiet until its `seq`, its screen
  class or its pane differs, so it does not hide the other workers. `--since` carries the time (Unix
  seconds) a background wait was first seen. Nothing needs to be dropped
  when the human answers: the worker's next turn moves its `seq`.
- Change `next` by hand in two cases. Add `--agent <name>` for a worker you started since the last
  run. Remove the entry of a worker you stopped or restarted yourself, or it is reported as a
  `crash`. If `next` is empty and there is no `--prefix`, nothing is left to watch.
- After `error`, `next` may be `null`: use the arguments of the failed call, corrected.
- Do not keep a second watcher running.

## The output

One line on stdout, a JSON object with these keys:

| Key | Value |
|---|---|
| `reason` | `gate`, `question`, `idle`, `crash`, `limit` or `error` |
| `agent` | the agent name, or `null` |
| `state` | the agent state when it woke: `working`, `idle`, `done`, `agent_waiting_input`, `unknown`, `gone`, `unreachable` |
| `screen` | the screen class (below), or `null` when the screen was not read |
| `seq` | the agent's change counter when it woke or `null` |
| `next` | the `--agent`, `--seen` and `--since` arguments for the next run, as one shell-quoted text; `null` after an `error` in the arguments |
| `detail` | one sentence for a person |
| `waited_s` | seconds it waited |

Exit status: 0 for the four wakes, 1 for `limit`, 2 for `error`.

## What each reason means and what the manager does

| Reason | When | The manager |
|---|---|---|
| `gate` | A turn ended at a gate: the worker's report says `STATUS: waiting` or `GATE:`, or the CLI printed `gate requested:` | Checks `flowbook task status <task>`, tells the human the gate is waiting. Never approves it. |
| `question` | The worker waits for a person: a permission, survey, folder-trust, auto-mode or other dialog (in any state but `working`: a dialog can show while Herdr reads `idle` or `unknown`), or its report says `STATUS: blocked` | Tells the human; relays the answer with `flowbook record answer`. Never answers a dialog itself. |
| `idle` | A turn ended with no gate and no question, and nothing changed for `--idle-s`. With screen `background`: a background command ran longer than `--background-s`, counted over all runs; reported once. With screen `unknown`: the screen could not be read as a known form | Reads the screen and `flowbook task status`; decides the next step. |
| `crash` | A watched agent is gone (exit and crash look the same), now runs in another pane, was expected (`--agent`, `--seen`, `--since`) but not running at the start, or the server was unreachable (or kept answering with errors) for `--down-s` (agents do not survive a server stop) | Runs `flowbook check --live` (T15) and tells the human. |
| `limit` | `--max-s` ran out and there was nothing to report | Runs the watcher again. |
| `error` | Bad arguments, a backend that cannot be used (for example an old protocol), or any other failure; `detail` names it | Fixes the call; tells the human if the backend is the cause. |

A turn end with a background command still running is not a wake: Claude starts a new turn by
itself when the command ends (T02).

## Screen classes

Read from the bottom of the screen on every turn end and every dialog state:
`permission`, `survey`, `trust`, `auto_mode` (Claude's "Teach auto mode about your environment?"
popup, T13 F7), `dialog` (a dialog of another kind), `working`, `background`, `gate`, `question`,
`idle`, `unknown`. A screen that matches none is `unknown`; it is never guessed.
A report whose `STATUS:` value is not `working`, `waiting`, `blocked` or `done` is `unknown` too.
`STATUS:` and `GATE:` count only in the agent's last output block (a file it printed earlier in the
turn may quote an old report); `gate requested:` from `flowbook stage done` counts anywhere in the
turn.
The forms are measured on Claude Code 2.1.337 to 2.1.351. Re-test on upgrades:
`python3 -m unittest tests.test_watch_classify` runs the 76 recorded screens.

## How it waits

Events from Herdr are the wake signal. A token-free poll runs under them: at the start, on every
reconnect, after every event and every `--poll-s`. The poll finds agents in panes made after the
subscription (Herdr sends them no status events) and subscribes again, finds changes lost while the
connection was down, and finds agents that are gone. It also re-reads the screen of every agent
whose turn has ended, because a dialog can show while Herdr reads `idle` (T02, reused panes).

`--max-s` holds also when the server is slow. Each call may take at most the time left, and an
alarm ends a run that is still going 5 s after `--max-s`, with the `limit` line. With the default
that is 545 s at most, under the 600 s of a foreground call.

The background clock goes on from run to run. `--background-s` (1800) is longer than one default run
(540), so the first run that sees a background wait puts its start time in `next` as `--since`, and
later runs count from there. The time between runs counts too. A hanging command is thus reported
once, in the fourth run if they follow each other at once. A new turn moves the worker's `seq` and
starts a new clock. Without `next` the clock starts again with each run. The clock of `--idle-s`
(300) always starts again with each run; it is shorter than a default run.
