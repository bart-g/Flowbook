# T02 spike: what Herdr really does

Date: 2026-12-07. Herdr 0.9.0 (client and server, socket protocol 22, stable channel).
Claude Code 2.1.337. macOS. Worker: fb-t02. Two rounds: round 1, then round 2 after the G1
check (`evidence/G1/check-T02-T03-T04.md`, part A; conflicts C1 to C3).

Raw output is in the evidence folder `~/work-tracker/flowbook/evidence/T02/raw/` (called `raw/`
below). Round 1: `raw/commands.log`. Round 2: `raw/round2/commands.log`, which holds every round-2
command and its full output in order, with a time stamp. Round 1 did not keep the output of five
peripheral commands; round 2 re-ran each of them, and the table cites the round-2 proof.

## Summary

- Every Herdr feature the plan depends on exists and works, except one: **there is no agent stop
  command**. Sending `/exit` to the agent works as a stop.
- `blocked` detection for Claude Code in a **healthy pane** was right every time a dialog was on
  screen: **41 of 41** (fresh panes: 16 permission and 12 survey prompts in round 1, 5 permission
  prompts in round 2; a pane reused after `/exit`: 5; a cleared pane: 3), plus 2 of 2 other
  dialogs. No false `blocked`.
- **But in a pane where an earlier Claude was killed, detection failed: 0 of 6.** Text left on the
  screen by the dead Claude makes Herdr read `idle` while a permission dialog is open. A prompt
  sent then is not refused: its Enter **approved the dialog**. Clearing the screen before the new
  start fixed it (3 of 3). A clean `/exit` left no such text (5 of 5 detected).
- A long tool call (90 s, with or without output) stays `working` the whole time. Herdr did not
  report `idle` during it. But `idle` only means "the turn ended": with a background command,
  Claude went `idle` and then woke itself 89 s later.
- A watcher **cannot rely on events and `idle` alone**. Events are the fastest signal, but it
  needs a poll underneath. See "Can a watcher rely on events and idle alone?".
- Model per agent works: pass Claude's own flag after `--`, for example `-- --model haiku`.
  Herdr does not know or report the model.
- Context-window use per Claude Code session **can** be read, but not from Herdr: the status-line
  JSON (live percent and window size) and the session log (peak, compactions).

## How the test was run, and safety

- `herdr --skill` was read and followed. This worker runs inside Herdr (`HERDR_ENV=1`).
- All agents, panes and worktrees were created in **isolated named sessions** with their own
  server and socket: `t02spike` (round 1) and `t02lab2` (round 2). Every write call set
  `HERDR_SOCKET_PATH` to that session's socket (helpers `raw/h.sh`, `raw/round2/h2.sh`). The live
  default session got only read calls (`agent list`, `workspace list`, `session list`).
- `--no-focus` was passed on every create, split and move.
- Worktrees came from a scratch repo in the session scratchpad, not from any project repo.
- Test agents ran on `haiku` with prompts under 30 words. One agent ran on `sonnet` for a single
  one-word reply, to prove model per agent.

## Tested command list

Status: **tested** = works as the plan needs, with output in `raw/`. **failed** = ran but did not
do what was needed. **missing** = Herdr has no such command. "r1" = `raw/commands.log`,
"r2" = `raw/round2/commands.log`.

| Need | Exact command | Status | Proof (output, shortened) |
|---|---|---|---|
| Isolated test server | `herdr --session t02lab2 server` | tested | `raw/round2/server-start.log`: `api socket: ~/.config/herdr/sessions/t02lab2/herdr.sock` |
| Target a session | `herdr --session t02lab2 workspace list` or `HERDR_SOCKET_PATH=<sock> herdr workspace list` | tested | r2: both return `{"workspaces":[]}` on the new server |
| Workspace create | `herdr workspace create --cwd <repo> --label t02-main --no-focus` | tested | r1: `"type":"workspace_created"`, `root_pane.pane_id:"w1:p1"` |
| Worktree create | `herdr worktree create --workspace w1 --branch spike-wt1 --base main --path <dir> --label t02-wt1 --no-focus` | tested | r1: `"type":"worktree_created"`, new workspace `w2`, root pane `w2:p1` with cwd in the worktree |
| Worktree list | `herdr worktree list --workspace w1` | tested | r1: entries `main` and `spike-wt1`, each with `open_workspace_id` |
| Pane split | `herdr pane split w1:p1 --direction right --cwd <repo> --no-focus` | tested | r1: new pane `w1:p2` |
| Pane run | `herdr pane run w2:p1 "pwd; git branch --show-current; echo PROBE_DONE"` | tested | r1: exit 0, prints nothing |
| Pane wait for output | `herdr pane wait-output w2:p1 --match PROBE_DONE --source recent-unwrapped --timeout 10000` | tested | r1: `"type":"output_matched"`; on no match `{"error":{"code":"timeout"}}`, exit 1 |
| Pane read | `herdr pane read w2:p1 --source recent-unwrapped --lines 10` | tested | r1: plain text of the pane |
| Pane process info | `herdr pane process-info --pane w2:p1` | tested | r1: foreground process `-zsh` with pid and cwd |
| Agent start | `herdr agent start spk2 --kind claude --pane w1:p2 --timeout 60000 -- --model sonnet --permission-mode default --session-id <uuid>` | tested | r1: `"agent_status":"idle"`, `interactive_ready:true` |
| Agent start, first time in a repo | same, in the new worktree | tested | r1: `{"error":{"code":"agent_not_ready",...}}`: Claude's folder-trust dialog. Answered with `agent send-keys spk1 down enter` |
| Agent start in a pane that hosted an agent | `herdr agent start lng ...` after `/exit`; `herdr agent start r2 ...` after a kill | tested, with a defect | r2: both start `idle`. After a kill, `blocked` is never reported (see the reused-pane section) |
| Agent send keys | `herdr agent send-keys spk1 down enter` | tested | r1: `{"type":"ok"}` |
| Agent prompt and wait | `herdr agent prompt spk1 "Reply with the single word PONG..." --wait --timeout 60000` | tested | r1: `"agent_status":"done"`; r2: the same call often returns `"idle"`. Both mean the turn ended |
| Agent prompt while blocked | `herdr agent prompt c1 "SECOND_PROMPT_MARKER" --wait --timeout 10000` | tested | r2: `{"error":{"code":"agent_blocked"}}`, exit 1. Screen before and after identical; marker not on screen (`raw/round2/screen-pwb-*.txt`). Only true when Herdr already says `blocked` |
| Agent wait | `herdr agent wait spk1 --until blocked --timeout 30000` | tested | r1: `"agent_status":"blocked"` |
| Agent get / list | `herdr agent get spk1`, `herdr agent list` | tested | r1 and r2: name, pane, status, cwd, `state_change_seq` |
| Agent read | `herdr agent read spk1 --source visible --lines 30` | tested | `raw/screen-*.txt`, `raw/round2/screen-*.txt` |
| Agent explain | `herdr agent explain r2 --verbose` | tested | `raw/round2/explain-reuse-crash-*.txt`: rule, region and evidence for the state |
| **Agent stop** | none | **missing** | `herdr agent` lists no stop command (`raw/help-groups.txt`). Workaround, r2: `herdr agent prompt lng "/exit" --wait` returns `agent_not_running`; then `agent get lng` returns `agent_not_found`, and `pane process-info` shows `-zsh` |
| Pane close | `herdr pane close w1:p3` | tested | r1: `{"type":"ok"}`; event `pane_closed` |
| Pane move | `herdr pane move w1:p5 --new-tab --no-focus`; `herdr pane move w1:p5 --new-workspace --label t02-moved --no-focus` | tested | r2: to a new tab in the same workspace the id stays `w1:p5`. To a new workspace it becomes `w3:p1` (`previous_pane_id: w1:p5`). `raw/round2/pane-move*.json` |
| Pane id reuse | `pane split` → `w1:p4`; `pane close w1:p4`; `pane split` again | tested (one case) | r2: the next pane is `w1:p5`, not `w1:p4`. Tab ids were not tested |
| Worktree remove | `herdr worktree remove --workspace w2` | tested | r1: dirty → `dirty_worktree_requires_force`; with `--force` → `worktree_removed`. r2, clean: `"forced":false,"type":"worktree_removed"`, then `git branch --list spike-wt2` still prints `spike-wt2`: **the branch is kept** |
| Workspace close | `herdr workspace close w1` | tested | r1: refused while linked worktree workspaces exist (`workspace_group_close_required`); after removal `{"type":"ok"}` |
| Socket API | `python3 raw/sock.py <sock> call ping` (newline-delimited JSON on the Unix socket) | tested | r2: `{"type":"pong","version":"0.9.0","protocol":22,...}` |
| Event subscription | `raw/sock.py <sock> subscribe '[{"type":"pane.agent_status_changed","pane_id":"w1:p1"}, ...]' <out>` | tested | `raw/events-w2p1.jsonl` (r1), `raw/round2/events.jsonl`, `raw/round2/events-updated.jsonl` |
| Wait for one event | socket `events.wait` with `{"match_event":{"event":"pane_agent_status_changed","pane_id":"w2:p1","agent_status":"done"}}` | tested | `raw/events-wait.json`: `"type":"wait_matched"` |
| Full state in one call | `herdr api snapshot` | tested | `raw/api-snapshot.json` |
| API schema | `herdr api schema --json` | tested | `raw/api-schema.json`: 102 methods, 27 subscription types |
| Push data onto a pane | `herdr pane report-metadata w1:p2 --source t02probe --agent claude --token ctx_pct=5` | tested | r2: the next `agent get r2` shows `"tokens":{"ctx_pct":"5"}` (`raw/round2/agent-get-after-report-metadata.json`) |
| Tell Herdr the Claude session | `herdr pane report-agent-session w1:p2 --source t02probe --agent claude --agent-session-id <id>` | **failed** | r2: exit 0, but the next `agent get` has **no `agent_session` key** at all, in a reused pane (`agent-get-after-report-session.json`) and in a never-reused pane (`agent-get-c1-after-report-session.json`). Round 1 also tried `report-agent --agent-session-id` and source `herdr:claude` with `--agent-session-path` (r1, exit 0, no read-back kept) |
| Herdr Claude integration | `herdr integration install claude` | not tested | it writes a hook into the global `~/.claude`, which would change every live session on this machine |
| Server stop with clients | `herdr session stop t02lab2 --json` with two subscribers connected | tested | r2: `"stopped":true`; both subscribers ended with a plain end of stream, exit 0, no closing event |
| Server restart | `herdr --session t02lab2 server` again | tested | r2: workspaces `w1`, `w3` and panes `w1:p1`, `w1:p2`, `w1:p3`, `w3:p1` come back with the same ids; `agent list` is empty |
| Delete the test session | `herdr session delete t02lab2 --json` | tested | r2: `"deleted":true`; `session list` shows only `default` |

### Behaviour notes the adapter must handle

1. `pane wait-output` also matches the **typed command line**. `--match PROBE_DONE` matched the
   echo of `echo PROBE_DONE` before the command ran. Use a marker built at run time.
2. `agent prompt` **without** `--wait` returns the state from before the prompt. Always use
   `--wait` or a following `agent wait`.
3. Slash commands that finish at once (`/clear`) return `agent_prompt_stalled`. `/exit` returns
   `agent_not_running`. Neither is a failure.
4. `agent prompt --wait` can end in `done` or `idle`. Both mean "the turn ended". The
   difference is Herdr's "seen" flag, not the agent.
5. Event names differ between subscribe and delivery. You subscribe to `pane.agent_detected` and
   receive `pane_agent_detected`. Status changes arrive as `pane.agent_status_changed`.
   `events.wait` uses underscores (`pane_agent_status_changed`).
6. `pane.agent_status_changed` subscriptions need one `pane_id` each. A pane created after the
   subscription gets no status events (round 2: pane `w1:p3` had 0 status events in its whole
   life; only its release event, a global type, arrived).
7. An agent leaving a pane, by `/exit` or by a kill, gives the same events:
   `pane_agent_detected` with `"released": true, "final_status": "idle"`, then
   `pane.agent_status_changed` to `unknown`. A watcher cannot tell a crash from a clean exit.
8. Agent names are cleared when the agent exits. A missing name means the agent is gone.
9. `state_change_seq` appears to be server-wide, not per pane: the values interleave across
   panes. It still rises on every change, so a poll can see that something happened.
10. Claude Code itself refuses a standalone `sleep 90` ("Blocked: standalone sleep"); a script
   that sleeps is allowed.
11. Herdr's Claude detection rules come from a manifest that updates itself
   (`~/.local/state/herdr/agent-detection/remote/claude.toml`, version `2026.10.11.1`). Detection
   can change without a Herdr upgrade.
12. The status line runs once before the first turn with `used_percentage: null`
   (`raw/statusline-input-first.json`). Treat that as "unknown".

## How reliable `blocked` is for Claude Code prompts

Method: `raw/blocked-trial.sh` (round 1) and `raw/round2/trial2.sh` (round 2). Each try sends a
tiny prompt with `agent prompt --wait`, records the returned state, saves the screen and checks it
for a dialog. Claude Code started with `--permission-mode default`, so a Bash command asks for
approval.

| Pane history | Prompt kind | Tries | Dialog on screen | Reported `blocked` | Missed | False `blocked` |
|---|---|---|---|---|---|---|
| fresh (r1) | permission | 20 | 16 | 16 | 0 | 0 |
| fresh (r1) | survey | 16 | 12 | 12 | 0 | 0 |
| fresh (r2 control, `c1`) | permission | 5 | 5 | 5 | 0 | 0 |
| reused after `/exit` (r2, `lng`) | permission | 5 | 5 | 5 | 0 | 0 |
| **reused after a kill** (r2, `r2`) | permission | 6 | 6 | **0** | **6** | 0 |
| reused after a kill, screen cleared first (r2, `r3`) | permission | 3 | 3 | 3 | 0 | 0 |
| fresh (r1) | trust dialog, `agent wait --until blocked` | 2 | 2 | 2 | 0 | 0 |

- In a healthy pane, every dialog was detected. The 8 round-1 tries with no dialog were turns
  where the model chose not to call the tool; Herdr reported `done` for all 8, correctly.
- Round 1's event stream had exactly one `blocked` event per dialog (30).
- Time from prompt to `blocked`: 1.7 to 3.9 seconds, including model time.
- `blocked` does **not** say which kind of dialog it is. A permission prompt shows
  "Do you want to proceed?"; a survey shows "Enter to select". A screen read tells them apart.
- The round-1 tries ran in one session, so they are not fully independent.

Limits: one Claude Code version, one Herdr version, haiku only, one terminal size, no Herdr
integration. Detection reads the screen. Re-run the trial scripts after a Claude Code upgrade,
a Herdr upgrade or a detection-manifest update.

## A fresh Claude in a pane that hosted an agent before

Tested in round 2 (`raw/round2/`). Three cases:

1. **After `/exit`.** `lng` exited and a new Claude started in the same pane `w1:p1`. Events:
   release (`released: true`), `unknown`, `pane_agent_detected`, `idle`. The new agent had the
   same name and worked normally: 5 of 5 permission dialogs detected.
2. **After a kill.** `kill -9` on the `claude` process of `r1` in pane `w1:p2` (to stand in for a
   crash). Events: release, then `unknown`; `agent get r1` → `agent_not_found`; the pane went back
   to `-zsh`. A new Claude `r2` started there and reached `idle`. Then **every permission dialog was
   missed: 6 of 6 reported `idle`** (first try plus 5 trials), both in the prompt result and in
   `agent get` after it.
   - Cause, from `agent explain r2 --verbose`: the rule `live_prompt_box` (priority 950, state
     `idle`) matched text the killed Claude left on screen: a stale `❯` prompt line followed by
     `zsh: killed claude --model haiku ...`. The correct rule `bash_permission_prompt`
     (priority 850, `blocked`) also matched, but lost on priority.
   - Effect: because Herdr said `idle`, a second prompt sent to `r2` was **not** refused with
     `agent_blocked`. Its Enter went into the dialog and **approved the command**; the file
     `reuse_probe.txt` was created (`raw/round2/screen-r2-blocked-*.txt`). Here the command was a
     harmless `touch` in a scratch repo. With real work it could approve anything.
3. **After a kill, with `clear` run in the pane before the new start.** `r3`: 3 of 3 dialogs
   detected.

Not tested: a Claude that dies by itself (only `kill -9` was used), and a pane whose old agent
was some other kind.

## Long tool calls

Tested in round 2 with `raw/round2/sample-long.sh`: send the prompt, then sample `agent get` and
the screen every 3 seconds for about 115 seconds. The commands were pre-allowed through a
per-agent `--settings` file, so no dialog appeared.

| Case | Samples `working` | Then | Events |
|---|---|---|---|
| Silent: `bash quiet.sh` (`sleep 90`, no output) | 3 s to 92 s, 30 samples, all `working` | `idle` at 95 s | one `working`, one `idle` |
| With output: `bash tick.sh` (a line every 5 s for 90 s) | 3 s to 92 s, 30 samples, all `working` | `idle` at 95 s | one `working`, one `idle` |
| Background: same script with `run_in_background` | **none**: all 42 samples `idle` | Claude woke itself when the job ended | `working` 2.4 s, `idle`; then 89 s later `working` 1.3 s, `idle` |

Files: `long-quiet.tsv`, `long-tick.tsv`, `long-bg.tsv`, `events.jsonl`.

- The Firstmate report that Herdr reads `idle` during a long foreground tool call did **not**
  happen here (Herdr 0.9.0, Claude Code 2.1.337, current detection manifest). Herdr matched the
  "esc to interrupt" text on screen the whole time.
- With a background command, `idle` came while work was still running, and the agent started a
  new turn on its own. `idle` is "turn ended", not "task finished".
- The 3-second poll missed both short background turns. The event stream caught both.
  `state_change_seq` jumped (9 → 11 → 13), so a poll that compares it can tell that something
  happened, though not what.

## Can a watcher rely on Herdr events and `idle` alone?

**No. Events should be the main signal, with a poll underneath.** The evidence:

| Finding | What it means for a watcher | Proof |
|---|---|---|
| Events caught every turn, including 1.3 s turns a 3 s poll missed | events are the best wake signal | `long-bg.tsv` against `events.jsonl` |
| A pane created after the subscription got 0 status events | needs a re-subscribe on new panes, or a poll to find them | `events.jsonl`, pane `w1:p3` |
| When the server stopped, subscriptions ended with a plain end of stream and no event | must reconnect, then re-read the state, since changes in the gap are lost | r2 `session stop`, subscribers exit 0 |
| After a restart, layout and ids came back, agents did not | on reconnect, re-read the state with `api snapshot` and compare with the records | r2 restart |
| `idle` came while a background command still ran, then the agent woke itself | `idle` is not "finished"; a wake on `idle` must check the screen or Claude hooks | `long-bg.tsv` |
| After a kill, a reused pane reported `idle` during real dialogs | neither events nor polled state can be trusted there; avoid the case | reused-pane section |
| Exit and crash give the same events | a release event needs a check of the task record and the screen | `events.jsonl` |
| Long foreground tool call stayed `working` | no false `idle` in that case on this version | `long-quiet.tsv`, `long-tick.tsv` |

So the watcher design is:

1. Keep one event connection as the wake signal.
2. Under it, run a cheap poll: on every (re)connect, and every N seconds (60 s is a start). The
   poll is `api snapshot` or `agent list` plus a compare of `state_change_seq`. It finds new
   panes to subscribe to, gaps after a dropped connection, and agents gone while disconnected.
   It costs no tokens.
3. Never start an agent in a pane whose last agent was killed or crashed. Use a new pane, or run
   `clear` first.
4. On `idle` or `done`, read the screen before waking the manager. Treat "Running in the
   background" as still busy.

This agrees with the T03 position (poll underneath, events to cut delay) for the reasons above.
It does not confirm T03's reason C1 (a false `idle` during a long foreground tool call) on this
version.

## Model per agent

Yes. Herdr passes native agent arguments after `--`:

    herdr agent start spk1 --kind claude --pane w2:p1 -- --model haiku ...
    herdr agent start spk2 --kind claude --pane w1:p2 -- --model sonnet ...

Proof: `raw/session-log-extract.jsonl`, a trimmed extract of the test sessions' logs (model and
token counts only, no text). Session `0a000000-...-0002` has `claude-sonnet-5-5`; every other test
session has `claude-haiku-5-5`. The status bars read `Haiku 5.5` (`raw/round2/screen-*.txt`) and
`Sonnet 5.5` (seen on screen in round 1; no screen capture kept). Herdr itself has no model field.

## Context-window use per Claude Code session

Answer: **possible, per session, but not from Herdr.** Three sources, all tested:

1. **Status-line input (live).** Claude Code runs the status-line command with JSON on stdin.
   It has `context_window.used_percentage`, `remaining_percentage`, `context_window_size`
   (1,000,000 for haiku here), `current_usage`, plus `session_id`, `transcript_path`, `model.id`
   and `cost.total_cost_usd`. Sample: `raw/statusline-input-sample.json`. Before the first turn
   `used_percentage` is `null` (`raw/statusline-input-first.json`). Captured with a per-agent
   settings file passed as `--settings` (`raw/probe-settings.json`).
2. **Session log (after the fact).** `~/.claude/projects/<cwd-slug>/<session-id>.jsonl`. Each
   assistant line has `message.usage`. Context used = `input_tokens + cache_read_input_tokens +
   cache_creation_input_tokens`. Peak = the largest value. Each compaction is a line with
   `type=system, subtype=compact_boundary` and `compactMetadata.trigger`, `preTokens` and
   `postTokens`. Tested: `/compact` wrote one with `trigger: manual, preTokens: 40506,
   postTokens: 11100` (`raw/session-log-extract.jsonl`). The log does **not** store the window
   size, so percent needs source 1 or a model table.
3. **Hooks (session identity).** `SessionStart` gets `session_id`, `transcript_path` and
   `source`: `startup`, `compact` or `clear`. `PreCompact` gets the trigger
   (`raw/sessionstart.jsonl`, `raw/precompact.jsonl`).

Session identity:

- `claude --session-id <uuid>` fixes the first session id, so the log path is known up front.
- `/clear` starts a **new** session id and a new log file (9 clears made 9 new files).
- A compaction keeps the same session id and file.
- So one task can span several Claude sessions. The adapter must follow `SessionStart`.

Herdr: `agent get` leaves out the `agent_session` field (it is absent, not null). Manual
`report-agent-session` calls did not add it. Herdr can carry numbers a hook pushes with
`pane report-metadata --token`.

## Known gaps

1. No `agent stop` command. Workaround: prompt `/exit`, check `agent_not_found`, then close the
   pane. A hung agent would need `send-keys ctrl+c` or a kill (a kill then poisons the pane; see
   gap 4).
2. `report-agent-session` did not add `agent_session` in any form tried. The rule for an
   accepted source is not in the CLI help.
3. Herdr's own Claude integration was not tested, because installing it changes the global
   `~/.claude` setup of every live session. It may fill `agent_session`, and it may change
   detection.
4. **A pane whose agent was killed reports `idle` during dialogs for the next agent** until the
   screen is cleared. Not tested: whether a Claude that dies by itself leaves the same text.
5. `blocked` does not tell a permission prompt from a survey; a screen read is needed.
6. Trust dialog: the first Claude start in a new repo blocks on "Do you trust this folder?". The
   default answer is "No, exit". Someone has to accept it once per repo.
7. Not tested: a remote machine; auto-compaction on a real long session; the `idle`/`done` "seen"
   difference with a TUI client attached; agents surviving a server restart while running; tab
   id reuse.
8. Detection is screen-based and its rules update on their own (behaviour note 11). All numbers
   here hold for one version pair and one manifest version.

## Recommendations

### T14 Herdr adapter

- Talk to the socket directly: newline-delimited JSON on a Unix socket, standard library only
  (`raw/sock.py` is 18 lines). Check `ping` for `protocol: 22` at start and refuse on a mismatch.
- Spawn: `worktree.create` with explicit `--path`, `--branch`, `--base` and no focus, then
  `agent.start` on the returned **new** root pane with native args
  `--model <stage model> --session-id <new uuid> --settings <flowbook settings>`.
- Never reuse a pane after a crash or kill. If a pane must be reused, run `clear` in it first.
  Record the `herdr agent explain` output in the evidence when a state looks wrong.
- Handle `agent_not_ready` at start: read the screen. If it is the trust dialog, stop and ask
  the human.
- Prompt: always wait, with a timeout. Before sending a prompt, read the screen and refuse if it
  shows a dialog, even when Herdr says `idle` (gap 4). Treat `agent_prompt_stalled` after a
  slash command as normal. Never resend after a timeout without reading the screen first.
- Stop: `/exit` (returns `agent_not_running`), confirm `agent_not_found`, then `pane.close`.
- Remove: `worktree.remove` refuses a dirty worktree. Report it; never pass `--force` without a
  human. The branch stays.
- Name agents by task key (pattern `[a-z][a-z0-9_-]{0,31}`). Key records by name plus worktree
  path, not by pane id: a pane moved to another workspace gets a new id.
- Run the adapter tests against a named session, never the live default session. Include the
  reused-pane and long-tool cases from `raw/round2/` as tests.

### T15 `wf reconcile`

- One `api snapshot` call gives workspaces, panes and agents. Add `worktree list` per repo and
  `git worktree list` for the git side. Layout and ids survive a server restart; agents do not.
- Match a task record to: agent name, worktree path, branch. Report these mismatches: record says
  running but no agent has that name; agent with no record; worktree with no workspace or the
  other way; branch left after a worktree was removed; dirty worktree on a closed task; a pane
  whose last agent was released while its task was running (possible crash).
- A closed pane id was not reused in the one case tested. Treat id reuse as unverified.

### Review item 8: zero-token watcher

- Events plus a poll, as in "Can a watcher rely on Herdr events and idle alone?". One
  standard-library process: one event connection (global types `pane.agent_detected`,
  `pane.created`, `pane.closed`, `pane.exited`, `worktree.removed`, plus
  `pane.agent_status_changed` per worker pane), and a poll on reconnect and every N seconds.
- Wake the manager only on: `blocked`; a turn end (`done` or `idle` after `working`) that the
  screen confirms is not a background wait; a release event (exit or crash) for a running task;
  and a timer for idle-too-long.
- On `blocked` or a turn end, read the worker's screen and classify it with plain text matching
  (permission, survey, trust, background wait) before waking the manager. Zero tokens.
- Context numbers can reach the watcher through a status-line script that appends to the wf
  event log, or that pushes `pane report-metadata --token ctx_pct=<n>`.

## PRD and plan changes

The full list is in `~/work-tracker/flowbook/evidence/T02/prd-changes.md`.

## Created and closed

| Item | Created | Closed |
|---|---|---|
| Named Herdr sessions `t02spike`, `t02lab2` | `herdr --session <name> server` | `session stop`, `session delete` |
| Round 1: workspaces `w1`, `w2`; worktree `spike-wt1`; panes `w1:p2`, `w1:p3` | create, split | close, `worktree remove --force` |
| Round 1: agents `spk1`, `spk2` (sonnet), `spk3` | `agent start` | `/exit` |
| Round 2: workspaces `w1`, `w2`, `w3`; worktree `spike-wt2`; panes `w1:p2` to `w1:p5` | create, split, move | `worktree remove`; the rest ended with the deleted session |
| Round 2: agents `lng` (twice), `r1`, `r2`, `r3`, `c1` | `agent start` | `/exit`; `r1` by `kill -9` (test); also one `caffeinate` child of `r1`, killed by a wrong pid pick |
| Event subscribers (3) | `raw/sock.py ... subscribe` | ended with their server |

Left on disk, all created by this spike and harmless: the scratch repo `spike-repo` in the
session scratchpad, with branches `spike-wt1` and `spike-wt2` and some empty probe files; 36 test
Claude session logs under `~/.claude/projects/-private-tmp-claude-501-s-777815405530-scratchpad-*`;
Claude Code's trust record for the scratch repo.

The live default session was only read.

## Cost

Round 1: 77 haiku calls (243,174 cache-write, 2,988,558 cache-read, 8,046 output tokens) and
1 sonnet call (18,410 cache-write, 21,348 cache-read, 5 output). Round 2: 33 haiku calls (394,050
cache-write, 950,049 cache-read, 3,302 output tokens). Claude Code's own figure for one first
haiku turn was 0.0036 USD. At that rate both rounds together are roughly 0.20 to 0.40 USD of
API-equivalent cost, under the 1 USD limit. The account is on a subscription, so it was billed as
quota, not USD.
