# T03: Firstmate study, ideas to borrow

Task: T03. Date: 2026-12-07. Worker: fb-t03.

## Status of this report

- **Read, not run.** Every finding comes from Firstmate's public README, docs and source. I did
  not install or run Firstmate. Bart has not yet answered whether a run is allowed.
  The task row asks for "one ship and one scout task". That part is still open. See
  [What a run should check](#what-a-run-should-check).
- **Pinned commit.** All `path:line` references are to
  [kunchenguid/firstmate](https://github.com/kunchenguid/firstmate) at commit
  `ac3e1a565c58ea5082fb3afb80733af482194bc7` (2026-12-07). MIT licence.
- **D1 holds.** This report proposes ideas only. Nothing here adds a dependency on Firstmate or
  copies its code.

## Firstmate in five lines

1. It is an "agent distro": instructions, skills, Bash scripts and state conventions in one
   cloned repo. You run your agent inside it (README.md:36-39).
2. One "first mate" agent talks to you. It spawns "crewmates", one per task, each in its own
   worktree and its own terminal tab (README.md:33).
3. A Bash watcher sleeps on the fleet and wakes the first mate only when something needs action
   (README.md:51).
4. Two task shapes: ship (a change, delivered by project mode) and scout (a report, never a PR)
   (README.md:47).
5. tmux is the reference backend. Herdr is one of ten backends, with its own CI lane
   (README.md:64, bin/fm-backend.sh:103, docs/architecture.md:308).

Flowbook's layer is different: flows per task type, user-defined levels and gates, evidence with
stale detection, scorecards and evals. Firstmate has none of that as a package. Its gates are the
delivery mode and the merge authority, set per project. So the overlap is the plumbing, as the
PRD says.

## Ideas to borrow

Priority: **P1** = take into the MVP task named. **P2** = note in the task, build later if needed.

### The two ideas the task row names

| # | Idea | What Firstmate does (read, not run) | What Flowbook should do | Task | Pri |
| --- | --- | --- | --- | --- | --- |
| 1 | Zero-token watcher | A Bash watcher sleeps, classifies wakes in Bash, and wakes the agent only for actionable reasons (docs/architecture.md:13). It is one-shot: one reason ends one cycle (docs/watcher-continuity.md:6). | A small stdlib Python watcher (D4). It sleeps, checks records and the backend, and prints one wake reason, then exits. The manager runs it again after each wake. No model tokens while waiting. | T14, T13 | P1 |
| 2 | Fixed wake vocabulary | Four wake kinds: `signal:` (new status lines), `stale:` (a quiet worker), `check:` (a poll result), `heartbeat:` (a periodic whole-fleet review) (AGENTS.md:284-290). | Use a small fixed set. Map review item 8's list to it: gate and question are `signal`, idle-too-long is `stale`, crash is `stale` with a dead verdict. Add `heartbeat` so the board is checked even when nothing fires. | T01, T13 | P1 |
| 3 | Push events are only a speed-up | Herdr protocol 16 can push `pane.agent_status_changed` over a Unix socket (docs/herdr-backend.md:931; bin/backends/herdr-eventwait.py:14). Polling still runs every cycle and is the permanent fallback (docs/herdr-backend.md:947). Any reader error falls back to polling (bin/backends/herdr-eventwait.py:35). | Poll first, as the floor. Add the Herdr event wait on top only to cut delay. Subscribe first, then read current state, so no edge is lost in between. | T14, T02 | P1 |
| 4 | Do not trust Herdr "idle" alone | Herdr's native idle is not accepted, because it reads idle while a worker waits on a long foreground tool call (docs/architecture.md:315). Busy state comes from the agent's own hooks instead. For Claude: `UserPromptSubmit`, `Stop`, `StopFailure`, `SessionEnd` (docs/architecture.md:287). | Record busy state from Claude hooks into the task's events. Use Herdr state only as a hint of activity. This is the direct answer to review item 8 ("detection is heuristic"). | T16, T14, T02 | P1 |
| 5 | Unknown is never idle | Every busy verdict is one of busy, idle, unknown, dead, with its source. Missing or stale data is unknown. Unknown is never turned into idle or busy. Only endpoint death gives dead (docs/architecture.md:285, 295-297). | Same four verdicts, each with a source, in the spec. The watcher wakes the manager on unknown that lasts too long, rather than guessing. | T01, T14, T15 | P1 |
| 6 | A thin backend seam | One dispatcher selects the backend and calls a short list of operations: capture, send text, send key, kill, target exists, busy state, agent alive, wait for transition, worktree path (bin/fm-backend.sh:1494-1922). A capability table says what each backend supports, for example `push=yes` for Herdr (bin/fm-backend.sh:558). Unknown backend names fail loudly (docs/architecture.md:312). The poll loop is named as the default event source (bin/fm-backend.sh:60). | Define the adapter as an interface of about eight operations plus a capability dict. Ship only the Herdr adapter, but keep a fake adapter for tests. The core never imports Herdr directly. This keeps "the core never names a specific tool" true. | T14, T01 | P1 |

### Other ideas worth borrowing

| # | Idea | What Firstmate does (read, not run) | What Flowbook should do | Task | Pri |
| --- | --- | --- | --- | --- | --- |
| 7 | A status line is an event, not current state | "A `state/<id>.status` line is a wake event, not current-state truth"; a separate script owns current state (AGENTS.md:67). | Keep `events.jsonl` as events. Derive current state by folding events, in one place. The board and reconcile read the fold, never the last line. | T01, T06, T10, T15 | P1 |
| 8 | Sparse status verbs with keys | Workers append only supervisor-actionable lines, not progress (AGENTS.md:404). Verbs: `working`, `needs-decision`, `blocked`, `paused`, `done`, `failed`, `resolved`, with an optional `[key=...]` (docs/fleet-ledger.md:43). | Give questions and blockers a key. A worker's line opens it; an answer closes it by key. Keep routine progress out of events. | T01, T12, T17 | P1 |
| 9 | Answer closes the decision | Sending an answer with `--resolve-key` closes that decision record at answer time (AGENTS.md:220). | `wf ask` answers carry the question key, so the open question closes in the same write. | T17 | P1 |
| 10 | Record format rules | The activity ledger is JSONL with `v`, `ts`, `event`, `task`. Readers ignore unknown members and events (docs/fleet-ledger.md:26). Its stated limit: no sequence number and no gap detection (docs/fleet-ledger.md:71). | Take the version field and the "ignore unknown" rule. Do better on the limit: add a per-task sequence number (the PRD's hash chain needs an order anyway). | T01, T06 | P1 |
| 11 | Durable wake queue with acknowledgement | Wakes go to a durable queue. The agent drains it at the start of a wake turn and acknowledges only after handling, so an interrupted turn re-handles the same wake (AGENTS.md:272-277; docs/architecture.md:578). | The watcher writes wakes to a file. The manager drains, acts, then acks by sequence number. A crash between drain and ack repeats the wake, it never loses it. | T13, T15 | P1 |
| 12 | No turn ends blind | A turn-end guard blocks the primary session from ending a turn while work is live and no watcher runs (AGENTS.md:270; docs/turnend-guard.md:3). For Claude, a Stop hook re-arms the watcher with no model tokens (docs/supervision-protocols/claude.md:6). | Add a manager-side hook: if tasks are live and no watcher is running, the manager may not end its turn. Consider the Stop-hook re-arm for Claude. | T16, T13 | P1 |
| 13 | Hooks know which pane they are in | Every task gets `FM_TASK_ID` in its environment. Manager-only hooks stand down when it is set (docs/architecture.md:357-359). | Set a task id variable in each worker pane. Manager hooks skip worker panes; worker hooks skip the manager. | T14, T16 | P1 |
| 14 | Worktree isolation assertion | Each ship brief tells the worker to check `pwd -P` and `git rev-parse --show-toplevel`, and to stop if it is in the primary checkout (docs/architecture.md:356; AGENTS.md:398). | Put the same check in the brief template and the worker skill. A failed check is a `blocked` event. | T11, T12 | P1 |
| 15 | Brief and record cannot diverge | The brief carries the delivery mode as a fixed machine-readable line, and spawn refuses a different value. "Each command refuses to guess the values it consumes" (docs/architecture.md:426-427). | The brief carries flow, level and gates as machine-readable lines. `wf` refuses to start a stage when the brief and the record disagree. | T11, T07 | P1 |
| 16 | Steering through a durable inbox | A steer becomes a durable record in the task's inbox. The worker's terminal gets only a fixed "doorbell" line. An unread message is re-rung, then escalated (AGENTS.md:218). | Send relayed `USER:` words through a file in the task record. Type only a short pointer line into the pane. This avoids long pastes into a busy composer. | T14, T13 | P1 |
| 17 | Data plane and lifecycle plane are separate | Text for the worker goes through `fm-send`. Interrupt, exit and relaunch go through a separate control script that verifies each action and never discards work (AGENTS.md:222). | Keep `send` (text) and `stop`/`interrupt`/`relaunch` (control) as separate adapter operations. Control never deletes a worktree. | T14 | P1 |
| 18 | Unlanded work is never torn down | Cleanup refuses to remove work that has not landed; "a refusal to discard is a finding" (VISION.md:53). A ship `done` is refused while its head exists only in the disposable copy (docs/architecture.md:429). | Worktree removal refuses when the branch has commits that are not pushed or merged. Close refuses a `done` whose head is not reachable from a pushed ref. | T14, T08 | P1 |
| 19 | Incarnation token | Each task's wiring gets a token. Events from an older incarnation are rejected (docs/architecture.md:300). | Stamp each worker session with an id at spawn. `wf` rejects events from a replaced session, for example after a relaunch. | T06, T15 | P2 |
| 20 | A decision is a held task | "A decision is simply a task held for the captain", with a reason and an optional `--until` date (AGENTS.md:374). | Show open human decisions on the board as held items with a reason and an optional date. | T10, T17 | P2 |
| 21 | Scripts own the mechanics | "Logic that can be exact lives in deterministic scripts; work that requires understanding lives in an agent" (VISION.md:34). "Evidence is never authorization" (VISION.md:28). | Write both lines into the manager and worker skills as rules. They match the PRD's "approvals human-only". | T12, T13 | P1 |
| 22 | A word ceiling for always-loaded instructions | The always-loaded contract has a ceiling of 9,000 words; a change that crosses it must prune (VISION.md:39). | Set a ceiling for the manager and worker skills. Make `wf eval static` fail when it is crossed. | T23, T12, T13 | P2 |
| 23 | Lab safety for Herdr tests | Never call an untargeted `herdr server stop`. Tests use only named, non-default `fm-lab-` sessions (docs/herdr-backend.md:996-1004). | Live Herdr tests and the spike use a named lab session and refuse `default`. | T02, T14, T20, T24 | P1 |
| 24 | Scout as a shape | Scout work leaves a report at `data/<id>/report.md` and never pushes (AGENTS.md:187). It can later be promoted to ship. | The `review` flow already covers read-only work. A research shape (report only) is used by the build plan itself (T02, T03). See change 9 below. | T19, T18 | P2 |
| 25 | Record hygiene report | Session start and heartbeat report orphan or inconsistent records; report only, no silent fix (docs/architecture.md:267-270). | `wf check` or `wf reconcile` lists orphan records and missing worktrees, and fixes nothing silently. | T15, T05 | P2 |

## Ideas not to borrow

| Idea | Why not |
| --- | --- |
| Ten backends | Flowbook needs Herdr only. The seam (idea 6) is enough to add more later. |
| Secondmates, remote homes | A second layer of managers. The PRD keeps one manager. |
| Relay (X and Discord replies), voice, calm mode | Out of scope for a workflow control layer. |
| No-mistakes pipeline and `+yolo` merge | Delivery and merge rules belong to project packs, not to the core. |
| `/stow` tiered memory with decay | Flowbook's feedback loop goes through change records checked by evals (T22, T25). Mixing in a second memory system would blur that. |
| Trace-context propagation | Useful later for observers. Not needed for the MVP. |

## A warning on size

Firstmate's own vision says to keep layers flat and scripts small, yet the repo is large: 282
files in `bin/`, 416 test files, `bin/fm-spawn.sh` at about 444 KB, `bin/fm-watch.sh` at about
283 KB, and `bin/backends/herdr.sh` at about 220 KB. Much of this handles ten backends, eight
harnesses and many edge cases found in the field. The lesson for Flowbook: borrow the contracts
(ideas 1 to 18), not the breadth. Set a size budget for the watcher and the Herdr adapter now
(change 7).

## PRD and plan changes the findings imply

None of these contradicts a settled decision (D1 to D4) or a stated PRD fact. Item 2 refines a
"should fix" proposal. I flag it so the manager can judge.

1. **Task table: give the watcher an owner.** Review item 8 adds a zero-token watcher, but no task
   names it. Proposal: extend T14's "Done when" with "watcher wakes on a forced blocked, done,
   stale and dead case, and falls back to polling when the event socket is closed"; extend T13
   with "the manager waits only on the watcher". (Ideas 1, 3, 11.)
2. **Review item 8: polling is the floor, events are a speed-up.** Change "a script sleeps on
   Herdr events" to "a script polls records and Herdr on a fixed cycle, and uses Herdr push events,
   when available, only to wake sooner". Add `heartbeat` to the wake list. State that Herdr `idle`
   is not proof of idle. (Ideas 2, 3, 4.)
3. **T02 scope: add four checks.** (a) Which Herdr protocol version has `events.subscribe` for
   `pane.agent_status_changed`. (b) Whether Herdr reads `idle` for a Claude worker during a long
   foreground tool call. (c) Whether a fresh Claude session started in a reused pane still reports
   status (Firstmate found Herdr ignores it for Pi: docs/herdr-backend.md:917). (d) Use a named,
   non-default lab session only. (Ideas 3, 4, 23.)
4. **T01 spec: add these contracts.** Busy verdicts busy, idle, unknown, dead, each with a
   source. Status verbs with keys. "A status line is an event; state is a fold." A version field,
   a per-task sequence number, and "readers ignore unknown members". (Ideas 5, 7, 8, 10.)
5. **T16 hooks: add a turn-end guard and a pane marker.** A manager hook that blocks a blind turn
   end while tasks are live. Busy-state hooks for Claude (`UserPromptSubmit`, `Stop`,
   `StopFailure`, `SessionEnd`). A task id variable so manager hooks skip worker panes. Whether this
   is a new H5 or part of H1 to H4 is for the spec author. (Ideas 4, 12, 13.)
6. **T14 scope: name the adapter operations.** About eight operations plus a capability dict, a
   fake adapter for tests, a durable steering inbox with a doorbell line, separate control
   operations, and a refusal to remove a worktree with unlanded commits. (Ideas 6, 16, 17, 18.)
7. **Add a size budget to the PRD.** A word ceiling for always-loaded skills, checked by
   `wf eval static` (T23), and a line budget for the watcher and the Herdr adapter. (Idea 22 and
   the size warning.)
8. **Landscape row: two small corrections.** tmux, not Herdr, is Firstmate's reference backend;
   Herdr is one of ten, with its own CI lane. The star count, listed as not verified, was 9,335 on
   2026-12-07 (GitHub API).
9. **Open question, not a change yet: a research flow.** The build plan uses "research" workers
   (T02, T03) whose output is a report. The MVP flows are bug, feature, task and review. Decide
   whether research is a fifth flow or a use of `review`. (Idea 24.)

## What a run should check

If Bart allows a run later, these are the claims above that a run would confirm or refute. Each
is marked read, not run, until then.

- A ship task and a scout task end to end on Herdr: worktree created, brief delivered, status
  lines written, report or PR produced, teardown refused while work is unlanded.
- Watcher idle cost: no model tokens spent while nothing happens.
- Wake latency with and without Herdr push events.
- Busy state from Claude hooks during a long tool call, compared with Herdr's own state.
- Cost of one ship and one scout run, to judge the 1 USD stop rule.
