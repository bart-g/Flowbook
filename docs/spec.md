# Flowbook spec

| Field | Value |
|---|---|
| Spec version | 0.1 (draft for review at build gate G1) |
| Date | 2026-12-07 |
| Source | PRD v2 and "PRD v2 review" in the Flowbook PRD and plan |
| Cited by | T05 to T11, and every later task |

## 0. How to read this spec

**Scope.** This spec defines the parts every later task builds on: the concepts, the task record
(`events.jsonl` and the rendered `task.md`), the stage output contract, the gate and level schema,
the human-only approval channel, evidence stamps and the state machine.

**Words.** MUST, MUST NOT, SHOULD and MAY have their usual meaning. "The CLI" is the `flowbook`
program. This spec writes it as `wf`, the shorthand the docs use. **Decided 2026-12-07 (G1
decision 5):** `flowbook` is the only installed command; no `wf` alias is installed by default, and
the docs say how to add one. "Agent" means any manager,
worker or subagent session. "Human" means the person who owns the project.

**Proposals.** A paragraph marked **Proposal** goes beyond the PRD. It is part of the spec only if
Bart accepts it at G1. Each one is also listed, with its reason, in the T01 PRD-change list.

**Decided.** A paragraph marked **Decided 2026-12-07 (G1 decision n)** records a choice Bart made
on the G1 decision list (`evidence/G1/G1-REPORT.md`, section 4). These are settled for this spec.
Approval of the spec as a whole is a separate step at G1.

| G1 decision | What is decided | Where |
|---|---|---|
| 1 | Config files are TOML; platform floor Python 3.11 or later, macOS and Linux | §0, §6.5 |
| 2 | Fresh-check rule at ship and close: option C (every check recorded in the current round must be fresh) | §6.5, §8.2, §10 C7 |
| 3 | The approval channel's limit is stated as written in §7.4 | §7.4 |
| 4 | Gate names `plan`, `impl`, `ship`, and `findings`, `respond` for the review flow | §6.1 |
| 5 | Nine-verb CLI for M1 (final list approved at G2); `flowbook` is the only installed command | §0, §11.2 |
| 8 | Usage and busy data live in a side file per task that `wf score` reads, not in `events.jsonl` | §2.4 |
| 12 | Close has no pushed-ref rule | §8.2 |

**Neutral words.** The core names no specific tracker, code host, build tool or report style. This
spec uses: *tracker* (where tickets live), *code host* (where changes are reviewed), *change
request* (the reviewable change on the code host), *build* (any build, test or deploy command
run by a pack), *report renderer* (any style of report). Packs map these words to real tools.
The core does depend on `git` for local version history (D3) and for the worktree stamp (§4).

**Config format. Decided 2026-12-07 (G1 decision 1):** config files are TOML, read with the
standard library's `tomllib`: `.flowbook/config.toml` and `.flowbook/flows/<id>.toml`. The CLI only
reads them; `wf init` writes the defaults from templates. This spec still shows config as a data
model in JSON-like notation, because the meaning is the same in any syntax. Field names and
meanings are fixed by this spec.

**Platform.** Standard library only (D4). **Decided 2026-12-07 (G1 decision 1):** Python 3.11 or
later (for `tomllib`), macOS and Linux. File locking uses `fcntl`, which is not on Windows.
**Proposal:** git 2.31 or later, because the stamp uses `--path-format=absolute` (§4.1)
(PRD-change item 13).

## 1. Concepts

| Term | Meaning |
|---|---|
| Project | One repository with a `.flowbook/` folder. Holds config, flows, stage skill overrides and the pack. |
| Pack | The project-specific adapters: source, code host, build and verify, report renderer, notify. The only place that names real tools. |
| Flow | An ordered list of stages for one task type, plus the gates placed between them. Defaults: `bug`, `feature`, `task`, `review`. |
| Stage | One step of a flow. It has a stage skill and an output contract (§5). |
| Attempt | One run of a stage. Attempts are numbered per stage per task, from 1, and never reused. |
| Round | One pass through the flow. Round 1 starts at creation. A reopen or a follow-up round starts the next round (§8.6). |
| Cursor | The stage the task will run next. Gate answers and lifecycle events move it. **At end** means the cursor is past the flow's last stage. |
| Gate | A human checkpoint after a stage (§6.1). It passes only when its required evidence exists, is fresh, and a human said yes through the human channel (§7). |
| Level | A named set of active gates. Optional and user-defined (§6.2). Default set: L1, L2, L3. |
| Raise trigger | A rule that raises the level: a named signal or a path pattern (§6.3). |
| Authority | Permission for actions outside the worktree: commit, push, open a change request, post, paid build. Set per project. A level never grants it (§6.4). |
| Actor | Who wrote an event: `human`, `manager`, `worker`, `subagent`, `cli`, or `hook`. |
| Channel | How an event reached the CLI: `agent`, `tty` or `code` (§7). Only `tty` and `code` are human channels. |
| Event | One line in `events.jsonl`. Events are the only source of truth (§3). |
| Task record | The folder `tasks/<id>/`: `events.jsonl`, the rendered `task.md`, stage files, evidence and outbox. |
| Stamp | The worktree content hash at a moment in time (§4). It ties evidence and gate answers to exact content. |
| Evidence | A file written or checked by a stage, recorded with its SHA-256 and the stamp (§4.3). |
| Check | A named piece of evidence with a result: `pass`, `fail` or `info`. Example names: `tests`, `lint`. |
| Fresh | A check is fresh when its stamp equals the current stamp. Otherwise it is stale. |
| Handoff | The file a stage writes at its end, which the next stage starts from (§5.3). |
| Outbox | Numbered drafts of anything to be posted. Posting needs a human yes that names the numbers. |
| Lesson | Feedback (a correction, a failed check, a review finding) recorded for the feedback loop. |
| Records | The folder `.flowbook/records/`. It is gitignored by the project and has its own local git history (D3). |
| Board | `board.md`, rendered from all task records. |
| Config version | The SHA-256 of the resolved config (§6.5), records folder excluded. Each task pins the version it started on, and a snapshot of that config is kept (§2.1). |
| Staging folder | A gitignored folder in the worktree where agents write stage files and drafts before the CLI takes them into the records (§2.2). |

## 2. Records layout and the single-writer protocol

### 2.1 Layout

```text
.flowbook/records/            # records.path in config; own git repo; gitignored by the project
  .lock                       # the records lock file (never committed)
  board.md                    # rendered
  tasks/<id>/
    events.jsonl              # the only truth for this task
    task.md                   # rendered
    context.md, plan.md, ...  # stage outputs declared with "at": "task" (§5.2)
    evidence/<stage>-<attempt>/   # stage outputs, handoff.md, check output
    outbox/<n>.md             # drafts
  config/<config version>.json # resolved config snapshot, written at task.created and task.config_migrated
  feedback/lessons.jsonl      # rendered from lesson events (Proposal: lessons live in task events)
  feedback/changes.md
```

`records.path` resolves to one absolute folder, shared by every worktree of the home repo (by
default inside the main checkout). Workers in other worktrees use the same records folder.

Task ids match `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`. The default form is `T<nn>`.

### 2.2 Who writes

Only the CLI writes inside the records folder. Agents and people read every file freely. Agents
MUST NOT edit records by hand or by shell command.

Agents write stage outputs, `handoff.md` and outbox drafts into the **staging folder** of the
task's home worktree (the worktree of the first repo, §4.4):
`<home worktree>/<records.staging>/<task>/<stage>-<attempt>/` (default `records.staging` is
`.flowbook/staging`). A task that spans repos has one staging folder, in the home worktree; the CLI
never reads staging in other repos. The staging folder MUST be gitignored by the home repo, so it
does not change the stamp.
The CLI takes the files in: `stage done` copies the attempt's staging folder into
`evidence/<stage>-<attempt>/` (and `"at": "task"` outputs to the task root), and `outbox add <file>`
copies a draft to `outbox/<n>.md`. Copies happen under the lock, after the data-rules scan, and
each copied file's SHA-256 goes into the event.

A client adapter for a client that has hooks MUST deny agent writes to the records folder (review
item 5); a client without hooks gets only detection: `wf check` detects such writes through the hash chain (§3.3) and the render check (§9.3).

### 2.3 Write protocol (one writer under a file lock)

Every command that changes a record runs these steps. The lock covers the whole records folder,
so there is exactly one writer at any time, across all tasks and all sessions.

1. **Lock.** Open `<records>/.lock` and take `fcntl.flock(LOCK_EX)`. Wait up to `records.lock_timeout_s`
   (default 10). On timeout, exit with an error and write nothing.
2. **Load and repair.** Remove any leftover render temp file (`*.flowbook-tmp`, see step 7) and a
   stale `.git/index.lock` in the records repo: holding the records lock proves no CLI commit is
   running, and only the CLI commits there. Read the task's `events.jsonl`. First drop a torn tail:
   if the last line has no trailing newline or does not parse, truncate the file to the end of the
   last good line. If the last complete lines are an incomplete batch (fewer than `batch.n` lines
   from `batch.first`), truncate them too: a batch is all or nothing. Then verify the full chain
   (§3.3). If anything was dropped, append a `record.repaired` event before anything else. Any
   other chain fault stops
   the command with an error; the CLI never repairs a broken chain silently.
   Then, because step 8 commits every task, do the same for every other task whose `events.jsonl`
   is not as last committed, and re-render its `task.md` if it is behind. Another fault in such a
   task does not stop the command: its folder is left as it is and out of the commit.
   A committed `events.jsonl` that was deleted, emptied or shortened is such a fault.
3. **Fold.** Compute the current state by applying all events to the state machine (§8).
4. **Validate.** Check that the new event is legal in that state, that its actor may write it, and
   that human-only events came through a human channel (§7). Refuse with a named reason otherwise.
5. **Scan.** Run the data-rules scan on the event data and on any new evidence or outbox file
   (review item 10). Refuse on a hit. The scan runs before the append, so a refused event leaves no
   trace. Exceptions, where a refusal writes CLI events on purpose: `contract.failed` (§5.4) and the
   new `gate.requested` after a stale yes (§8.2).
6. **Append.** Seal the events (§3.3). When one command writes more than one event, each carries
   `batch: {"first": <seq of first>, "n": <count>}`. Write all new lines in one `os.write` on a file
   opened with `O_APPEND`, then `os.fsync`.
7. **Render.** Re-render `task.md` and `board.md`. Write each to `.<name>.flowbook-tmp` in the same
   folder, `fsync` it, then `os.replace` it over the old file. The records repo's own `.gitignore`
   lists `.lock` and `*.flowbook-tmp`, so step 8 never commits them.
8. **Commit.** Commit the change to the records git history (`git add -A`, except the files held
   back in step 2, then `git commit`). A commit failure does not undo the append: the events file
   is the truth. `wf check` reports uncommitted records, and the next write commits them.
9. **Unlock.**

**Sync.** When `records.remote` is set, a separate sync process pushes the records history. It
never runs inside the lock or inside an agent's command. It retries with backoff and works offline.
A hung push therefore cannot block a worker (review item 4).

**Crash safety.** A kill at any step leaves a valid record: before step 6 nothing changed; during
step 6 at most one incomplete batch exists, which step 2 removes whole (so a `stage.done` never
survives without the `gate.requested` written with it); after step 6 the event is durable and
only the renders or the commit lag. The next write fixes both, because step 2 clears a stale
`index.lock` and step 8 commits everything not yet committed, except the files held back in step 2.

**Human channel and the lock.** A command that needs the `tty` challenge (§7.2) runs the challenge
**before** step 1, never while holding the lock. It then takes the lock and runs steps 2 to 9 as
usual: step 4 re-validates the answer against the state at that moment. If the state changed so
that the answer no longer applies (for example the gate was withdrawn), the command is refused and
the human is asked again.

### 2.4 Usage and busy data (side file)

**Decided 2026-12-07 (G1 decision 8):** usage data (tokens, context use, cost) and busy data
(whether an agent session is working or idle) are not events. They live in a side file per task,
which `wf score` reads. Reason: they arrive every agent turn, and an event means one records commit
(§2.3 step 8), so a per-turn event would mean a commit per turn.

**Proposal** (the shape of the side file; the task that builds the usage hooks owns the details):

- Path: `<records>/usage/<task>.jsonl`, one JSON object per line.
- The usage hooks append to it with one `os.write` per line on a file opened with `O_APPEND`. They
  do not take the records lock and do not run the write protocol. This is the one exception to
  "only the CLI writes inside the records folder" (§2.2).
- It is not part of the truth: nothing folds it, it has no hash chain, and no guard reads it.
  A torn last line is skipped by readers.
- It holds numbers, times and ids only, never prompt or output text. The data-rules scan does not
  run on it.
- The records repo's `.gitignore` lists `usage/`, so the file never causes a commit. `wf score`
  reads it and writes its results through `score.written`.

## 3. `events.jsonl`

### 3.1 Envelope

One JSON object per line, UTF-8, ending with `\n`. Every event has these keys:

| Key | Type | Meaning |
|---|---|---|
| `v` | integer | Envelope version. This spec defines `1`. |
| `seq` | integer | 1 for the first event of the task, then +1 per event. No gaps. |
| `ts` | string | UTC time, RFC 3339, seconds precision, `Z` suffix. |
| `task` | string | Task id. Equals the folder name. |
| `type` | string | Event type from the catalogue (§3.4). |
| `actor` | object | `{"kind": <actor kind>, "id": <string>}`. |
| `channel` | string | `agent`, `tty` or `code` (§7). |
| `data` | object | Type-specific fields. `{}` if none. |
| `batch` | object, optional | `{"first", "n"}` when one command wrote several events (§2.3 step 6). |
| `prev` | string | `hash` of the previous event; 64 zeros for `seq` 1. |
| `hash` | string | SHA-256 hex of this event's canonical form (§3.3). |

Unknown keys inside `data` MUST be kept and ignored by readers, so that newer CLIs can add fields.
An unknown `type` or `v` is an error for state-changing commands and a warning for `wf check`.

**Actor identity.** The backend adapter sets `FLOWBOOK_ACTOR=<kind>:<id>` when it starts an agent
session. The CLI refuses a worker event for a task not assigned to that worker. This prevents
accidents (two workers writing to each other's records). It is not a security boundary.
Human-only events take the actor from the human channel, never from this variable.

### 3.2 Canonical form

The canonical form of an object is
`json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`.
Lines on disk are the canonical form of the full event, including `hash`.

### 3.3 Hash chain

- To seal: set `prev`, compute `hash = sha256(canonical(event without "hash"))`, then add `hash`.
- To verify: for each line in order, check `seq` = line number, `prev` = previous `hash`
  (64 zeros for the first), and that `hash` recomputes. Report the first bad `seq`.
- Appendix A gives a worked example with real values. T06 SHOULD use it as a test vector.

**Limit, stated plainly.** The chain detects an edit, a deletion, a reorder or an insertion that
does not recompute every later hash. It cannot stop an agent running as the same OS user from
rewriting the whole chain. The records git history is the second check: `wf check` compares the
committed `events.jsonl` with the file on disk and reports any change to a committed line.

### 3.4 Event catalogue

"Who" is the actor kind that may write the event. **H** means human-only: the event MUST arrive
through a human channel (§7). State effects are defined in §8.

| Type | Who | `data` fields | Effect |
|---|---|---|---|
| `task.created` | manager, H | `title`, `flow`, `goal`, `criteria[]`, `output`, `level{proposed, chosen, reason}` (absent if no levels), `repos[]` (§4.4), `config_version`, `links[]` (`{kind, ref}`, for example a tracker ticket), `parent?`, `follows?` | creates task, state `ready`, cursor = first stage, round 1 |
| `task.assigned` | manager | `worker`, `session` (`continue`/`fresh`) | sets worker |
| `task.updated` | manager | any of `title`, `output`, `links[]` | — |
| `task.repos_changed` | manager, H | `repos[]` (the full new list, §4.4), `reason` | replaces `repos`; only in `ready`, `gate` or `shipped` (§4.4) |
| `task.criteria_changed` | H | `criteria[]`, `reason` | replaces criteria |
| `task.config_migrated` | H | `from`, `to`, `reason` | pins new config version; writes its snapshot |
| `stage.started` | manager, worker | `stage`, `attempt`, `round`, `session`, `worker`, `stamp` | `ready` → `running` |
| `attempt.aborted` | manager, H, cli (only inside a `task.cancelled` batch) | `stage`, `attempt`, `reason` (for example `worker_lost`) | `running`/`blocked` → `ready`; cursor stays; next attempt |
| `contract.failed` | cli | `stage`, `attempt`, `missing[]` | none (counted in scorecards) |
| `stage.done` | worker, manager | `stage`, `attempt`, `status` (`done`/`split`), `handoff{done, next}`, `outputs[]` (`{path, sha256}`), `stamp` | `running` → `ready` or `gate` |
| `stage.blocked` | worker, manager | `stage`, `attempt`, `reason`, `questions[]` (question numbers `n`) | `running` → `blocked` |
| `stage.unblocked` | worker, manager | `stage`, `attempt`, `answer_refs[]` | `blocked` → `running` once every question listed in `stage.blocked` is answered |
| `gate.requested` | cli | `gate`, `after_stage`, `resume_cursor`, `resume_state` (`ready` or `shipped`), `requested_by` (actor), `stamp`, `requires[]` with status each | adds a pending gate; → `gate` |
| `gate.answered` | H | `gate`, `answer` (`yes`/`changes`/`back`), `back_to?`, `comment`, `stamp` | removes the pending gate; see §8.2 |
| `gate.withdrawn` | cli | `gate`, `reason` (`level_lowered`, `retyped`, `cancelled`, `config_migrated`, `answer_changes`) | removes the pending gate |
| `level.raised` | manager, worker, cli | `from`, `to`, `reason`, `trigger?` | may request gates (§8.4) |
| `level.lowered` | H | `from`, `to`, `reason` | may withdraw gates |
| `evidence.added` | worker (own running attempt), cli | `stage`, `attempt`, `path`, `sha256`, `bytes`, `kind` (`output`/`check`/`log`/`external`), `check?`, `result?` (`pass`/`fail`/`info`), `stamp` | marks older results of the same check superseded. Only in `running`, for the running attempt. The CLI computes `stamp` and `sha256`; values given by the caller are ignored |
| `question.asked` | worker, manager | `n`, `text`, `options[]`, `recommendation` | — |
| `question.answered` | H, manager (`relayed: true`) | `n`, `answer`, `relayed` | — (scorecards count relayed answers apart) |
| `note.added` | any | `kind` (`decision`/`note`), `text` | — |
| `correction.added` | worker, manager, H | `date`, `did`, `wanted` | — |
| `lesson.added` | worker, manager, H | `text`, `source` (event `seq` or file), `home_file` | — |
| `outbox.drafted` | worker, manager | `n`, `path`, `sha256`, `target` (generic, for example `change-request-comment`) | — |
| `outbox.approved` | H | `drafts[]` (non-empty list of `{n, sha256}`) | drafts → `approved` (§8.9) |
| `outbox.posted` | H, pack adapter (`cli`) | `n`, `sha256`, `ref` | `approved` → `posted`; refused if the file's SHA-256 differs from the approved one |
| `outbox.withdrawn` | worker, manager, H, cli (only inside a `task.cancelled` batch) | `n`, `reason` | `drafted`/`approved` → `withdrawn` |
| `task.shipped` | manager | `stamp`, `links[]` (for example the change request) | `ready` → `shipped` |
| `round.started` | manager | `round`, `entry_stage`, `reason`, `source`, `repos[]?` | `shipped` → `ready`; optional new `repos[]` (§4.4) |
| `cancel.requested` | worker, manager | `reason` | none; shown as waiting on the human |
| `task.cancelled` | H | `reason` | → `closed` (`cancelled`) |
| `task.retyped` | H | `from_flow`, `to_flow`, `to_level?`, `cursor`, `carried[]`, `config_version`, `reason` | see §8.5 |
| `task.closed` | manager, H | `resolution` (`done`/`superseded`), `reason`, `superseded_by?`, `stamp` (null if the worktree is gone) | → `closed` |
| `task.reopened` | H | `round`, `entry_stage`, `repos[]`, `reason` | `closed` → `ready`; `repos[]` is the new list (§4.4) |
| `approval.code_issued` | cli | `action` (a human-only event type), `code_sha256`, `expires`, `bound{}` | — (§7.3) |
| `approval.code_used` | cli | `code_sha256`, `event_seq` | — |
| `score.written` | cli | `path`, `sha256` | — |
| `record.repaired` | cli | `truncated_bytes`, `reason` | — |

`task.closed` with `resolution: superseded` is human-only. `task.closed` with `done` may come from
the manager when the guards in §8.2 hold.

**Decided 2026-12-08 (decision M1-1, option A):** the CLI writes `attempt.aborted` and
`outbox.withdrawn` only inside the batch of a human `task.cancelled` (§8.2), as it writes
`gate.withdrawn`. Outside such a batch the CLI may not write them.

A `question.answered` with `relayed: true` is the manager's word that the human answered. Nothing
proves it. This is accepted because answers are not approvals; scorecards count relayed answers
separately, and the docs MUST say that a relayed answer is not proof.

## 4. Worktree stamp and evidence freshness

Workers do not commit, so a commit cannot tie evidence to content (review item 2). The stamp is a
hash of the worktree content instead.

### 4.1 Stamp algorithm (one repo)

```sh
wt=<worktree>
idx=$(git -C "$wt" rev-parse --path-format=absolute --git-path index)   # git 2.31+
d=$(mktemp -d); tmp="$d/index"            # a path that does not exist yet
if [ -f "$idx" ]; then cp "$idx" "$tmp"; fi   # no index: git starts from an empty one
GIT_INDEX_FILE=$tmp git -C "$wt" add -A       # tracked and untracked, ignored files left out
GIT_INDEX_FILE=$tmp git -C "$wt" write-tree   # prints the stamp
rm -rf "$d"
```

The CLI runs the same steps through `subprocess`, with the worktree passed explicitly, so the
current folder does not matter. Properties, checked in a scratch repo (main worktree run from
another folder, linked worktree, repo with no index yet):

- A clean worktree stamps to the tree of `HEAD`.
- Any change to a tracked file, and any new untracked file that is not ignored, changes the stamp.
- Undoing the change gives back the old stamp.
- Ignored files, which include `.flowbook/records/`, do not change it.
- The real index is never touched, so the human's staged changes stay as they are.

### 4.2 Freshness

The current stamp is computed when a command needs it. A check result is **fresh** when its
`stamp` equals the current stamp, and **stale** otherwise. Only the latest `evidence.added` for a
given check name counts; earlier ones are superseded.

In v1 any change anywhere in the worktree makes every check stale. This forces reruns after a
one-line fix. It is accepted for v1. Later versions MAY let a check declare the paths it covers.

### 4.3 Evidence rules

- Evidence files live under `tasks/<id>/evidence/<stage>-<attempt>/`, or at the task root for
  outputs declared `"at": "task"`.
- Every evidence event records the file's SHA-256. `wf check` reports a file whose content no longer matches.
- The CLI always computes `stamp` and `sha256` itself. An agent cannot hand in a stamp.
- A result is self-reported by the stage that ran the check. Evidence is accepted only while that
  stage attempt is `running`, so a result cannot be added while a gate is pending.
- An output reference `<stage>:<path>` counts as a **pass** when the latest attempt of that stage
  recorded it, the file is non-empty, and its SHA-256 still matches the recorded one. The stamp is
  not compared: an output is a document about the work (a plan, review findings), and later code
  changes do not make it untrue. A *check* (`tests`, `lint`) tests the content, so a check must
  also be fresh (§4.2).
- Large or sensitive files (`kind: external`) stay outside git in the records folder and are
  listed by path and checksum. The data rules still apply.

### 4.4 A task that spans more than one repo

`task.created.data.repos` is a list of `{id, path, worktree, branch, target, base}`:

| Field | Meaning |
|---|---|
| `id` | `[a-z][a-z0-9_-]{0,31}`, unique within the task. Used in stamps and in `<repo id>:<glob>`. |
| `path` | the repo's main checkout |
| `worktree`, `branch` | where the work happens |
| `target` | the branch the change will land on |
| `base` | the full commit id the work starts from; path triggers diff against it (§6.3) |

The first entry is the **home** repo: its records folder holds the task record, its config governs
the task (§6.5), and its worktree holds the staging folder (§2.2). The `.flowbook/` folder of any
other repo is not read for this task.

**Changing repos.** Worktrees and branches change over a task's life: a reopen after the change
was merged needs a new worktree and branch, and a follow-up round may rebase onto a newer target.
`task.repos_changed` (manager or human; only in `ready`, `gate` or `shipped`), `task.reopened` and
`round.started` carry the new list. Rules:

- The home repo stays first and cannot be removed. Each repo keeps its id for life.
- Repos other than the home repo MAY be added (with a new id) or removed. A removed id leaves the
  stamp, so every check goes stale.
- Any field of an entry other than `id` MAY change, the home repo's `worktree` included. The staging
  folder moves with the home worktree; this is safe because no attempt runs in these states.
- A new `base` MUST be a commit on the repo's `target` branch: the CLI checks
  `git merge-base --is-ancestor <base> <ref>`, where `<ref>` is the remote-tracking ref of `target`
  when one exists (it moves only on fetch) and the local `target` branch otherwise. So an agent
  cannot move `base` onto its own unlanded work to hide changed paths from path triggers. The
  client adapter's hook H1 MUST also block agent commands that move branch refs (for example
  `git branch -f`, `git update-ref`), as it blocks commit and push.
- A changed worktree gives a new stamp, so every check goes stale, as for any content change.

For such a task, a stamp is an object `{"<repo id>": "<tree>", ...}` with one entry per repo. It is
fresh only when every entry matches. For display, the short form is the first 12 hex characters of
`sha256` over the sorted lines `<id>=<tree>`. A one-repo task uses the same object form with one entry.

## 5. Stage output contract

### 5.1 Stage definition

```json
{
  "id": "plan",
  "skill": "skills/plan/SKILL.md",
  "outputs": [
    {"path": "PLAN.md", "required": true},
    {"path": "plan.md", "at": "task", "required": false}
  ],
  "handoff": ["Status", "Done", "Next", "Acceptance criteria"],
  "checks": [],
  "read_only": false,
  "session": "continue",
  "budget": {"context_pct": 60, "steps": null}
}
```

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique within the flow. `[a-z][a-z0-9_-]*`. |
| `skill` | yes | Stage skill path. A project override in `.flowbook/skills/<id>/SKILL.md` wins over the default. |
| `outputs[]` | no | Files the stage must or may write. `path` is relative and MUST NOT contain `..`. `at` is `stage` (default: the attempt's evidence folder) or `task` (the task root). |
| `handoff[]` | no | Required handoff fields. `Status`, `Done` and `Next` are always required and need not be listed. |
| `checks[]` | no | Check names this stage must record with a `pass` or `fail` result before it is done. |
| `read_only` | no | If true, the stage must not change the worktree: its end stamp must equal its start stamp. |
| `session` | no | `continue` (default) or `fresh`. Resolved stage → flow → project. |
| `budget` | no | `context_pct` and `steps`. Resolved per key: stage → flow → `budgets` in project config → `context_pct` 60, `steps` none. Reaching one makes the stage stop with `status: split`. |

### 5.2 Outputs

A required output MUST exist and be non-empty when the stage is done. Optional outputs are
recorded if present.

### 5.3 Handoff

Each attempt writes `handoff.md` in its staging folder; the CLI copies it to the evidence folder. Each field is a level-2 heading with the
field name, followed by a non-empty body:

```markdown
## Status
done

## Done
...

## Next
...
```

`Status` is `done` or `split`. A stage that needs an answer does not end; it records
`stage.blocked` instead. The handoff is the only thing the next stage may assume, so that a
`fresh` session can start from files alone.

### 5.4 Checking the contract

When a stage ends, the CLI, under the lock:

1. Checks that the task is `running` this stage and attempt, for this worker.
2. Checks every required output, every handoff field, and every declared check result.
3. On any miss: records `contract.failed` with the list, changes no state, and exits non-zero.
4. On success: takes in the staging folder (§2.2); computes the stamp; evaluates path triggers
   (§6.3) and records any `level.raised`; for a `read_only` stage, compares the stamp with the one in
   `stage.started`;
   records one `evidence.added` per output and then `stage.done`; then records `gate.requested`
   for this stage's gate if active, and for any gate a raise made owed (§8.4). All of this is one batch.

### 5.5 Split

With `status: split`, the stage wrote what it has. The cursor stays on the same stage and the next
attempt continues from the handoff. The manager MAY instead create a subtask (`task.created` with
`parent`). Either choice is recorded, so scorecards can count splits.

## 6. Gate and level schema

### 6.1 Gates

Gates are declared in the flow:

```json
"gates": {
  "plan": {"after": "plan"},
  "impl": {"after": "review"},
  "ship": {"after": "confirm", "label": "Ship", "requires": ["tests"]}
}
```

The PRD short form `"plan": "after plan"` MUST be accepted and means `{"after": "plan"}`.

| Field | Required | Meaning |
|---|---|---|
| name (key) | yes | Unique within the project. Shared across flows: `plan` in two flows is the same gate kind. |
| `after` | yes | A stage id in this flow. At most one gate per stage. |
| `requires[]` | no | Check names or output paths (`<stage>:<path>`) that MUST pass at the gate's `yes`: a check as a fresh pass, an output by SHA-256 (§4.3). Default: the required outputs of the `after` stage. |
| `rebind` | no | **Proposal.** Default `true`: the `yes` is bound to its stamp. If the stamp changes before the first stage start after it, the answer is stale and the gate is requested again (§8.2, "Stale yes"). For the final gate, ship and close need the final stamp (§6.5 "Final gate"). |
| `label` | no | Display name on the board and in `task.md`. Lets a project use its own word for a gate while the core keeps the name. |

Gate answers are human-only and are always one of: `yes` (go on), `changes` (run the same stage
again), `back` with `back_to` (return to a named earlier stage). No config can make a gate
answerable by an agent.

**Default gates. Decided 2026-12-07 (G1 decision 4):** the core gate names are `plan`, `impl` and
`ship`, which the default `bug`, `feature` and `task` flows declare. The default `review` flow
declares `findings` (after the stage that writes the review findings, before any draft) and
`respond` (after the stage that writes the drafts, before the outbox approval). A pack may show
its own word through `label` (for example the code host's name for a change request); the core
names do not change. The
stage lists of the four default flows are not in this spec; the task that writes the default flows
owns them, and they MUST pass §10.

### 6.2 Levels

```json
"levels": {
  "L1": {"gates": ["ship", "findings", "respond"]},
  "L2": {"gates": ["plan", "ship", "findings", "respond"]},
  "L3": {"gates": ["plan", "impl", "ship", "findings", "respond"]},
  "default": "L2"
}
```

**Decided 2026-12-11 (decision M1-2):** the default levels list the review gates `findings` and
`respond`, at every level, so the default `review` flow stops at both whatever the level.

- `levels` is optional. The key `default` is reserved; every other key is a level name.
- Levels are ordered by the order in which they are declared, lowest first. A level MAY add
  `"rank": <int>` to set the order explicitly; then every level must have one.
- A level's `gates` lists gate names. A name that a flow does not declare is ignored for that flow.
- A flow MAY declare `"levels": [...]` to limit which levels it supports. Default: all.
- `default` MUST name a declared level.

**Active gates.** For a task in flow F at level L, the active gates are the gates F declares whose
names are in L's list. A gate F declares that no level lists is never active, and `wf check` warns.

**Three modes, all valid:**

| Mode | Config | Active gates |
|---|---|---|
| Default levels | the shipped L1 to L3 above | per level |
| Custom levels | any names, any number, any gates | per level |
| No levels | `levels` absent | every gate the flow declares, always |

In no-levels mode: `task.created` has no `level`; raise and lower are refused with "this project
has no levels"; raise triggers in config are an error for `wf check`.

**Direction.** Any agent or the CLI MAY raise a level. Only a human MAY lower one (`level.lowered`
is human-only). A raise to above the top level is refused. A level MAY have `"gates": []`
(no stops); that is still a level, and is different from no-levels mode.

### 6.3 Raise triggers

```json
"raise_triggers": [
  "unclear_root_cause",
  "file_outside_plan",
  "public_api_change",
  {"paths": ["src/billing/**", "src/auth/**"], "min_level": "L2"},
  {"signal": "touches_migrations", "min_level": "L3"}
]
```

| Form | Fires when | Effect |
|---|---|---|
| String | an agent reports the named signal (`level raise --signal <name>`) | up one level |
| `{"signal", "min_level"}` | the named signal is reported | up to `min_level` if lower |
| `{"paths", "min_level"}` | at `stage.done`, a path changed between the task `base` and the new stamp matches a glob | up to `min_level` if lower |

Changed paths are `git diff --name-only <base> <stamp>` per repo. For a task with more than one
repo, a glob MAY be written `<repo id>:<glob>` to apply to one repo only. Globs use `**` for any
number of folders. A raise from a trigger is written by the CLI with `trigger` set. A trigger never lowers.

### 6.4 Authority

```json
"authority": {
  "commit": "human",
  "push": "human",
  "open_change_request": "human",
  "post": "outbox",
  "paid_build": "approval"
}
```

| Value | Meaning |
|---|---|
| `human` | Only the human does it. The client adapter blocks it for agents. |
| `outbox` | Agents draft; the human approves by number; then the human or the pack posts. |
| `approval` | Each run needs a one-use human approval (hook H2). |
| `agent` | Agents may do it. Opt-in per project (D5). |

Default: as above. Authority does not depend on level. Hook H2 takes the commands that count as
paid builds from the key `paid_builds` (§6.5) of the project config and of the task's pinned config
together, read when the worker is started; with no pattern in either it does nothing (decision M2-15).

### 6.5 Config schema

The resolved config is one object: `config.toml` and every `flows/<id>.toml` file merged, with
flows under `flows`. Unknown top-level keys are an error, so typos are caught.

| Key | Type | Req. | Default | Meaning |
|---|---|---|---|---|
| `version` | int | yes | — | Config schema version. This spec: `1`. |
| `records` | object | no | see below | `path` (`.flowbook/records`), `staging` (`.flowbook/staging`), `remote` (none), `lock_timeout_s` (10) |
| `levels` | object | no | absent = no levels | §6.2 |
| `raise_triggers` | list | no | `[]` | §6.3 |
| `authority` | object | no | §6.4 | keys `commit`, `push`, `open_change_request`, `post`, `paid_build` |
| `budgets` | object | no | — | `max_live_workers` (int), `ask_above_usd` (number), `context_pct` (int, 60) |
| `locks` | object | no | `{}` | resource name → max holders (int ≥ 1) |
| `session` | string | no | `continue` | `continue` or `fresh` |
| `approval` | object | no | — | `code_ttl_min` (30), `tty_timeout_s` (120) |
| `data_rules` | list | no | core default | `{name, pattern}`: a Python regular expression. A hit refuses the write (§2.3 step 5). The core default holds generic patterns only (private key blocks, `password=`/`secret=`/`token=` followed by a long value). Packs add their own. |
| `paid_builds` | list | no | `[]` | command patterns (strings) of the project's paid builds, for hook H2 (§6.4); at most 1,000 bytes each, 8,192 for the list as quoted in the hook command |
| `pack` | object | no | — | adapter module paths: `source`, `code_host`, `verify`, `report`, `notify`; `skills_required[]` |
| `flows` | object | yes | — | flow id → flow |

A **flow** is `{stages[], gates{}, levels[]?, rounds{entry}?, close{requires[]}?, session?, budget?}`.
`stages` is a non-empty list of stage definitions (§5.1). `gates` follows §6.1.

**Required checks for ship and close. Decided 2026-12-07 (G1 decision 2, option C).** Ship
(`task.shipped`) and close (`task.closed done`) test three sets. A check name in more than one set
takes the strictest rule.

- **Fresh set F.** `close.requires` if the flow declares it; otherwise the `checks[]` of the last
  stage, in flow order, that declares any. Every check in F MUST be a fresh pass (latest result
  `pass`, stamp equal to the current stamp). F holds check names only, never output references.
- **Round set R.** Every check with a `pass` or `fail` result recorded in the current round, by any
  stage, declared or not. Every check in R MUST be a fresh pass. So a check that ran in this round
  and was then made stale by a later edit in the same round blocks ship and close until it runs
  again.
- **Pass set P.** Every other check named in the `checks[]` of any stage that has run in this task:
  in practice, checks of stages before the current round's entry that did not run in this round.
  The latest result of each MUST be `pass`. Freshness is not required, because such a check is not
  re-run in the round and would otherwise block close forever.

A check in R that is stale at ship or close needs a stage attempt that records it again: answer
`back` to its stage at the final gate, or declare the check again in a later stage (§5.1). `wf
check` warns about flows where this will happen (C7). Results superseded by a `back` answer (§8.2)
no longer count; the re-run stages record new ones.

Gate `requires` are judged at that gate's `yes` (§8.2), not at ship or close.

**Final gate.** The final gate of a task is the active gate whose `after` stage comes last in
flow order (for example `ship` after `confirm`, even if a `close` stage follows). If it has
`rebind`, ship and close need the current stamp to equal the **final stamp**: the stamp of the
final gate's `yes` in the current round, or, if stages ran after the final gate in the current
round, the stamp in the last of their `stage.done` events.

**No empty F by omission.** `wf check` (C7) fails a flow whose F is empty unless every stage is
`read_only`. It warns when `rounds.entry` comes after the stage that defines F, because then a
round that changes code cannot re-run F and can never close.

**Rerun warning (option C).** `wf check` (C7) warns when a stage that declares checks is followed,
later in flow order, by a stage that is not `read_only` and does not declare the same checks. If
that later stage changes content, the earlier checks go stale and are in R, so ship and close are
refused until they run again. The warning names the check, the stage that records it and the
later stage. It is a warning, not an error: the later stage may not change anything. A stage that writes
only its stage files (outputs, handoff, drafts) should be declared `read_only`: those go to the
gitignored staging folder (§2.2), so they never change the stamp, and the warning stays quiet.

**Which config.** "The project config" is the `.flowbook/` folder of the home repo's main checkout,
the checkout that holds the records folder. The CLI never reads config or stage skill overrides
from a task worktree. A worker that edits `.flowbook/` in its own branch changes nothing until the
change lands on the main checkout, and even then a running task keeps its pinned version until a
human migrates it. `wf check` warns when a task's changed paths include `.flowbook/`.

The **config version** is the SHA-256 of the canonical form (§3.2) of the resolved config. Files
under the records and staging folders are not part of it. The text of the project's own brief
template (`.flowbook/templates/brief.md`), if it has one, is part of the resolved config as
`brief_template`, so it is pinned with the config version (decision M1-3).

## 7. Human-only actions and the approval channel

### 7.1 Human-only actions

These events MUST arrive through a human channel. The CLI refuses them on the `agent` channel,
whatever flags are given (`--by-human` only asks for the human channel; it is not proof):

`gate.answered`, `level.lowered`, `outbox.approved`, `task.cancelled`, `task.retyped`,
`task.reopened`, `task.criteria_changed`, `task.config_migrated`, `task.closed` with `superseded`,
`outbox.posted` when it is not written by a pack adapter (decision M2-24), and `question.answered`
when not marked `relayed`.

### 7.2 The `tty` channel

The CLI accepts the `tty` channel only when all of these hold:

1. Neither `FLOWBOOK_AGENT` nor `FLOWBOOK_ACTOR` is set. The backend adapter sets both when it
   starts an agent session; a client adapter also sets `FLOWBOOK_AGENT` where the client allows it.
2. Standard input is a terminal and `/dev/tty` opens.
3. The CLI prints a fresh challenge (6 characters from `secrets`, no look-alike characters) to
   `/dev/tty`, and the person types it back within `approval.tty_timeout_s` (default 120 seconds).
   The challenge runs before the records lock is taken (§2.3).

The event records `channel: "tty"` and `actor: {"kind": "human", "id": <OS user>}`.

### 7.3 The `code` channel

For when the human is not at a terminal the CLI can use (for example, answering through the manager):

1. Any actor asks for a code for one human-only action (`approval request <event type> <args>`).
   `gate.requested` asks for one on its own when a `notify` adapter exists. The CLI creates the code
   and records `approval.code_issued` with only the code's SHA-256, an expiry (`approval.code_ttl_min`)
   and what it is bound to: task, event type, and its arguments (gate and answer, draft numbers and
   their SHA-256, target level, and so on) and the stamp. A code for `task.cancelled` or for `task.closed`
   with `superseded` is not bound to the stamp, because those actions do not approve content
   (decision M1-7); instead, such a code is refused once the task is reopened after it was issued
   (decision M1-9). This works in every state, `closed` included.
2. The CLI hands the code to the pack's `notify` adapter, which shows it to the human somewhere
   agents do not read (the pack decides where). The code never goes into records or agent output.
   The notify message MUST show, in plain words, the task id and title, the event type and every
   bound argument (for example "T07, gate plan, answer: yes, stamp 3f2a…"). The human reads what
   the code does from the notify message, never from an agent's description.
3. The answer is fixed when the code is issued, not when it is used. There is one code per
   possible answer: `gate.requested` issues one code for `yes` and one for `changes`; any other
   answer (`back` to a named stage, a lowering, a list of draft numbers) needs its own
   `approval request`. The human chooses by giving one code and not the others. Whoever types it
   (the human, or the manager relaying the human's words) runs the human-only command with
   `--code <code>`; arguments that differ from the bound ones are refused.
4. The CLI accepts it once, only for the bound action, arguments and stamp, and only before expiry.
   The event records `channel: "code"` and `actor: {"kind": "human", "id": <the notify target id>}`,
   and an `approval.code_used` event follows in the same batch.

If no `notify` adapter is configured, only the `tty` channel exists.

### 7.4 Threat model

- **Blocked:** an agent that runs a human-only command by mistake, or as an ordinary step. The CLI
  refuses it on the `agent` channel, and the client hook denies the command (enforcement in the PRD).
- **Detected:** a hand edit of records (hash chain and git history, §3.3); a human-only event without
  a human channel (`wf check`).
- **Not prevented:** an agent running as the same OS user that sets out on purpose to pass the
  `tty` check, for example by opening a pseudo-terminal and reading the challenge. Only a boundary
  outside that user (a separate OS user, or a `notify` target the agent cannot read) stops this.
  The `code` channel with such a target is the strongest option in v1. The docs MUST say this,
  and a client without hooks gets the CLI checks only.

**Decided 2026-12-07 (G1 decision 3):** this limit is stated as written. Docs and the PRD MUST NOT
call the human channel "a channel agents cannot use".

## 8. State machine

### 8.1 Task states

| State | Meaning |
|---|---|
| `ready` | Waiting for the stage at the cursor to start. The state right after creation. |
| `running` | A stage attempt is in progress. |
| `blocked` | The running attempt waits for an answer. |
| `gate` | A gate is pending. No stage may start. |
| `shipped` | The flow's last stage is done and the change is out for review on the code host. |
| `closed` | Finished. `resolution` is `done`, `cancelled` or `superseded`. Closed tasks stay on the board. |

Folded state also holds: cursor, round, current attempt per stage, level, active and pending gates,
worker, config version, latest result per check, outbox state, open questions.

### 8.2 Transitions

| From | Event | To | Guard |
|---|---|---|---|
| — | `task.created` | `ready` | id unused; flow exists; level valid or absent; cursor = first stage |
| `ready` | `stage.started` | `running` | stage = cursor; no pending gate; config version matches; worker assigned |
| `running` | `stage.done` (`done`) | `gate` or `ready` | contract met (§5.4). Cursor = next stage. If the stage has an active gate, or a gate is owed (§8.4), `gate.requested` follows in the same batch with `resume_cursor` = that next stage, and state is `gate`. Else state `ready` |
| `running` | `stage.done` (`split`) | `ready` | cursor stays; next attempt continues |
| `running` | `stage.blocked` | `blocked` | — |
| `blocked` | `stage.unblocked` | `running` | every question named in `stage.blocked` has a `question.answered` |
| `running`, `blocked` | `attempt.aborted` | `ready` | cursor stays; the next start is a new attempt. For a lost worker, a crash, or a restart |
| `gate` | `gate.answered` `yes` | `gate`, `ready` or `shipped` | human channel; every `requires` item passes (§4.3: checks fresh, outputs by SHA-256). The gate leaves the pending set. When the set is empty: state per *Leaving `gate`* below, cursor = the furthest `resume_cursor` (in flow order) of the gates answered since the state became `gate` |
| `gate` | `gate.answered` `changes` | `ready` | human channel; cursor = the gate's `after` stage (next attempt); other pending gates are withdrawn (`answer_changes`). If the gate had `resume_state: shipped`, `round` + 1 |
| `gate` | `gate.answered` `back` | `ready` | human channel; `back_to` is the gate's `after` stage or an earlier one; cursor = `back_to`; check results recorded by `back_to` and every stage after it in this round are superseded; other pending gates are withdrawn. If the gate had `resume_state: shipped`, `round` + 1 (then "this round" is the round just ended) |
| `gate` | `gate.withdrawn` | `gate`, `ready` or `shipped` | gate no longer active (level lowered, retyped, config migrated); when the pending set is empty, state per *Leaving `gate`* below |
| `ready` | `task.shipped` | `shipped` | cursor at end; flow declares `rounds`; F, R and P hold (§6.5); current stamp equals the final stamp if the final gate has `rebind` (§6.5) |
| `ready` | `task.closed` `done` | `closed` | cursor at end; F, R and P hold (§6.5); current stamp equals the final stamp if the final gate has `rebind` (§6.5); no pending gate; no open question; no draft in `drafted` or `approved` |
| `shipped` | `round.started` | `ready` | round + 1; cursor = `entry_stage` |
| `shipped` | `task.closed` `done` | `closed` | no pending gate, no open question, no draft in `drafted` or `approved`; and either (a) the current stamp equals the `task.shipped` stamp, so the required checks that were fresh at ship are still fresh; or (b) the worktree is gone (the change landed and the worktree was removed), and the event comes through a human channel with `stamp: null`. A manager close with a changed worktree is refused: start a round instead |
| any but `closed` | `task.cancelled` | `closed` | human channel. In the same batch: `attempt.aborted` (reason `cancelled`) if an attempt is running or blocked; `gate.withdrawn` for each pending gate; `outbox.withdrawn` for each draft not yet posted |
| any but `closed` | `task.closed` `superseded` | `closed` | human channel; `superseded_by` names a task |
| `ready`, `gate` | `task.retyped` | `ready` or `gate` | human channel; a running or blocked attempt must be aborted first (§8.5) |
| `closed` | `task.reopened` | `ready` | human channel; resolution is `done` or `cancelled` (a superseded task is not reopened; work goes on in its successor); `round` = current round + 1 (§8.6) |

**Stale yes.** If a gate has `rebind: true` and the stamp changes between `gate.answered yes` and
the first `stage.started` after it, that start is refused and the CLI records a new
`gate.requested` (a refusal that writes an event, §2.3 step 5), with `resume_cursor` = the
refused stage. Only the first start after a `yes` is tested, and only a `yes` given in the current
round with no `round.started`, `task.reopened` or `task.repos_changed` since. Those three events
end the test for every earlier answer: a new round re-runs its gates from the entry stage, and a
rebase or worktree swap is a deliberate content change. So the first start of a follow-up round
after a rebase is not refused. For the final gate, see §6.5.

**Meaning of `done`.** `task.closed done` means the work of the task is finished. It does not
claim that the change was accepted or landed on the code host: that is an outcome, read by the
optional code-host adapter into the scorecard (PRD "Numbers (outcome)"). A manager close from
`shipped` path (a) is therefore allowed without a landing signal.

**No pushed-ref rule. Decided 2026-12-07 (G1 decision 12):** close does not require the worktree's
head to be on a pushed ref. Workers do not commit, and review or research tasks may have no commit
at all. The separate rule that refuses to remove a worktree with uncommitted changes stays; it
belongs to the backend adapter, not to this spec.

**Leaving `gate`.** When the pending set becomes empty, the state becomes the `resume_state` of the
gates answered (`shipped` if any of them had `resume_state: shipped`, else `ready`).

**Required checks.** The sets F, R and P are defined in §6.5; F is never empty by omission. Close and
ship are refused with the name of each failed, missing or stale check. The one exception is the
`shipped` close path (b) in the table above, where the worktree is gone and a human closes with
`stamp: null`.

**Config version.** If the project config hash differs from the task's pinned `config_version`,
the CLI refuses `stage.started`, `stage.done`, `task.shipped` and `task.closed`. Recording events
(notes, evidence, questions) still work. A human `task.config_migrated` re-pins the version; any
gate that the new config makes inactive is withdrawn, and any newly active gate after a done stage
is requested. A migration is refused when the new config changes the stage list of the task's flow;
use retype (§8.5) instead (decision M1-8).
It is also refused when the task's level does not exist in a new config that has levels, or when the
new config adds levels to a task that has none; use retype with a level instead (decision M1-10).
When the new config has no levels, a migration removes the task's level; the human sees this, and
the gates that stop or start applying, before confirming. Until a human migrates, cancels or
supersedes it, the task keeps its level and the refusals above say so; a retype does not remove a
level (decision M1-14).

Events not in this table (notes, questions, outbox, corrections, lessons) are allowed in every
state except `closed`, where only `note.added`, `lesson.added` and `approval.code_issued` are allowed.
`approval.code_used` may also be recorded on a closed task, in the batch of the human-only event
its code approved (§7.3 point 4; decision M1-8).
`evidence.added` is allowed only in `running` (§4.3).

### 8.3 Stage attempts

Attempts are numbered per stage, from 1, across all rounds. `changes`, `back` and `split` all lead
to a new attempt of the cursor stage. Evidence of earlier attempts stays on disk.

### 8.4 Level changes during a task

- `level.raised` may make a new gate active whose `after` stage is already done in the current
  round, with the cursor past it. That gate is **owed**.
  - In `ready`: the CLI records `gate.requested` for it in the same batch, with `resume_cursor` =
    the current cursor. A `yes` therefore never moves the cursor back.
  - In `running` or `blocked`: no state change. The owed gate is requested at the end of the running
    stage, in the `stage.done` batch (§5.4). There is no `running` → `gate` transition.
  - In `gate`: it is added to the pending set at once.
  - In `shipped`: the CLI records `gate.requested` at once, with `resume_cursor` = at end and
    `resume_state: shipped`. The task is in `gate` until it is answered, then back in `shipped`.
    A `changes` or `back` answer moves it to `ready` and adds 1 to `round`, exactly as
    `round.started` would, with the cursor at the gate's `after` stage or `back_to`. Its review
    outputs are judged by SHA-256 (§4.3), so a `yes` is possible without rework; gates whose
    `requires` list checks need those checks re-run first, so the human answers `back` for that.
- At `stage.done`, path triggers are evaluated first, then gates are requested. A raise from a path
  trigger can therefore activate the gate of the stage that just ended.
- `level.lowered` (human) may make a pending gate inactive. The CLI records `gate.withdrawn`.
- In no-levels mode there are no level events.

### 8.5 Lifecycle: task type change mid-flow (`task.retyped`)

Human-only. Allowed in `ready` or `gate`; a running or blocked attempt is aborted first. The task moves to the current config (new `config_version` and snapshot). The CLI:

1. Maps done stages of the old flow to stages of the new flow with the same id. Only the current
   round counts, and only the latest attempt of each stage. Only stages before the old flow's
   cursor count, so a stage the task was sent back to and every stage after it run again
   (decision M1-6). A mapped stage counts as done only if
   the attempt recorded every output that the **new** flow's stage definition requires, and their
   recorded SHA-256 still matches.
2. Sets the cursor to the first stage of the new flow that is not done. Every stage from the cursor
   on runs again, even if it was done in the old flow; its old outputs stay on disk for reference.
3. Carries a gate `yes` over only if the new flow has a gate with the same name after a mapped
   stage, and the answer's stamp is still fresh. Every other active gate whose `after` stage is
   before the cursor is requested again, with `resume_cursor` = the new cursor. Pending gates of the
   old flow are withdrawn (`retyped`). `carried[]` lists what was kept.
4. Keeps the level if the new flow supports it; otherwise the human must give one in the same
   command (`to_level`). `to_level` may also be given by choice and may be lower or higher. The
   batch then holds a `level.raised` or `level.lowered` event (human channel, reason `retyped`), so
   scorecards see the change like any other. A retype that gives a level to a task that had none
   sets it inside `task.retyped`, with no `level.raised` or `level.lowered` event.

### 8.6 Lifecycle: shipped, follow-up rounds, reopen

- **Follow-up rounds on your own change request.** A flow that ships declares
  `"rounds": {"entry": "<stage id>"}` (for example `execute`). After `task.shipped`, review feedback
  on the change request leads to `round.started` (manager), which moves the cursor to `entry`.
  The round then runs to the end of the flow again, and every active gate from `entry` onward
  applies again in the new round. Gates before `entry` keep their answers.
- **Known findings (`review` flow, decision M2-23).** The `context` stage lists in
  `known-findings.md` the findings of earlier rounds and the findings already on the change. The
  `review` stage marks each one as fixed or still open and never raises it again as new.
- **Reopen after the change is merged.** `task.reopened` is human-only and starts the next round at
  `entry_stage` (default: the flow's `rounds.entry`, else the first stage). Use it when the scope is
  the same. For new scope, create a new task with `follows: <id>`.
- **Cancel.** An agent records `cancel.requested`. Only the human records `task.cancelled`, whose
  batch aborts a running attempt and withdraws every draft not yet posted (§8.2). The worker
  learns of it because its next CLI call is refused ("task closed: cancelled"); the manager then
  stops the worker's session through the backend. Evidence and drafts stay on disk.
- **A task that spans two repos.** See §4.4: one record in the home repo, one worktree per repo,
  and stamps that cover every repo. Gates and checks apply to the whole task. A change in either
  repo makes every check stale.

### 8.7 Resume

After a crash or restart, the state is the fold of the events. `wf reconcile` compares it with the
backend (live panes) and git (worktrees, branches), and reports differences. It assumes nothing and
changes nothing without a command. When a worker is gone, the manager records `attempt.aborted`
and starts a new attempt.

### 8.8 Gate lock signal for hooks

The client adapter's gate lock (hook H3) blocks worktree edits while the folded state of the task
that owns the worktree is `gate`, `shipped` or `closed`. It reads the state from a read-only
command (`wf status <task> --json`, which prints the folded state, cursor and pending gates).
The same command reports `read_only`, and while it is true the hook also denies the edit tools on
files in the task's worktrees, the staging folder left open (decision M2-21).

### 8.9 Outbox drafts

Each draft number has its own state: `drafted` → `approved` → `posted`, and `drafted` or `approved`
→ `withdrawn`. Numbers start at 1 per task and are never reused; a changed draft is a new number.

- `outbox.approved` is refused as a whole if any number is unknown, not `drafted`, or its file's
  SHA-256 differs from the `outbox.drafted` one. An approval with no numbers is refused.
- `outbox.posted` is refused unless the draft is `approved` and the file's SHA-256 still equals the
  approved SHA-256. Editing a draft after approval therefore blocks the post.
- `task.cancelled` withdraws every draft not yet posted; `task.closed done` is refused while any
  draft is `drafted` or `approved` (post or withdraw it first).

## 9. `task.md` and the board

### 9.1 `task.md` (rendered, never edited)

The first line is `<!-- rendered by flowbook from events.jsonl; do not edit -->`.

Fields table, in this order:

| Field | Source |
|---|---|
| ID, Title | `task.created`, `task.updated` |
| State | folded state, with resolution when closed |
| Flow | flow id, and previous flows after a retype |
| Stage | `<flow> · stage <n> <name> · attempt <a>`, plus `· GATE <label>` while one is pending |
| Round | folded round |
| Level | current level, then `(proposed P, chosen C)`, then each raise `raised to L<n>: <reason>`. `none` in no-levels mode |
| Gates | each active gate: `passed`, `pending`, `stale` or `to come`; inactive gates listed as `off` |
| Repos | one line per repo: id, branch, worktree; home marked |
| Worker, Session | `task.assigned` |
| Links | `links[]` (tracker ticket, change request, and so on) |
| Config version | pinned hash |
| Record | `seq <n> · <short hash> · <ts>` of the last event. This replaces a hand-kept Version field. |

Sections, in this order: Goal; Acceptance criteria; Output; Done so far (the `Done` field of each
handoff, newest last); Next (from the latest handoff, or the pending gate or question); Questions
(open and answered); Evidence (path, check, result, fresh or stale); Outbox (number, target, state);
Notes and decisions; Corrections; Lessons.

### 9.2 Board (rendered)

`board.md` has four sections, each a table with one row per task:

1. **Waiting on you:** pending gates, open questions, outbox drafts waiting for approval, cancel requests.
2. **Active:** `ready`, `running`, `blocked`.
3. **Shipped:** waiting on review of the change request.
4. **Closed:** every closed task. Closed tasks are never dropped.

Columns: ID, title, flow, state, stage, level, pending gate, worker, round, last event time.
Sorting is fixed: sections 1 to 3 by task id; section 4 by the `ts` of the closing event, newest
first, then task id. The same records always give the same bytes.

### 9.3 Render check

Rendering is a pure function of the events and each task's pinned config snapshot (§2.1): no
clock, no environment, no live config. The board also lists, as `missing`, each task named in
the last records commit whose `events.jsonl` was deleted.
Folding and `wf check` C3 use the same snapshot, so a later
config change never changes how an old task reads. `wf check`
renders every task and the board in memory, compares with the files, and reports each difference.

## 10. Invariants checked by `wf check`

| # | Invariant |
|---|---|
| C1 | Every `events.jsonl` chain verifies; `seq` has no gaps; every `v` and `type` is known. |
| C2 | Committed events in the records history match the file on disk line by line. |
| C3 | Folding every task's events hits no illegal transition. |
| C4 | Every human-only event has channel `tty` or `code`. |
| C5 | `task.md` and `board.md` equal a fresh render. |
| C6 | Every evidence file's SHA-256 matches its event. |
| C7 | Config: every gate `after` names a stage of its flow; one gate per stage at most; every level gate name is declared by some flow; `default` exists; every `min_level` exists; no triggers without levels; stage ids unique per flow; output paths relative with no `..`; fresh set F not empty unless every stage is `read_only`; a warning if `rounds.entry` comes after the stage that defines F; a warning for each check that a later non-`read_only` stage can make stale (rerun warning, §6.5). |
| C8 | Every stage skill path resolves; every skill a pack declares as a dependency exists (review item 12). |
| C9 | The records folder and the staging folder are gitignored by the home repo; the records folder is its own git repo whose `.gitignore` lists `.lock`, `*.flowbook-tmp` and (Proposal, §2.4) `usage/`. |
| C10 | Records are committed (warning, not error). |
| C11 | Every pinned `config_version` has a snapshot whose hash matches. |
| C12 | Every `base` in `repos[]` is an ancestor of its `target` (§4.4). |
| C13 | No open task has a level while the live config has no levels (notice, not error; the exit code does not change; decision M1-15). |

T05 maps the existing S1 to S8 checks onto these and adds any that are missing.

## 11. Operations and the CLI

The spec defines events, not command names. This table maps the PRD's commands to events.

| PRD command | Events written |
|---|---|
| `wf task new` | `task.created` (and `task.assigned` if a worker is given) |
| `wf brief <task> <stage>` | none; prints the assignment (fields in §11.1) |
| `wf stage done <task>` | `contract.failed`, or `evidence.added`… `stage.done` [`gate.requested`] |
| `wf gate request / approve / reject` | `gate.requested` (written by the CLI as a side effect of `stage done` and raises; the command itself only re-requests a gate that went stale or was withdrawn, and records the caller in `requested_by`); `gate.answered` (H) |
| `wf level raise` | `level.raised`; with `--by-human`, `level.lowered` (H) |
| `wf evidence add` | `evidence.added` |
| `wf outbox add / list / approve` | `outbox.drafted`; none; `outbox.approved` (H) |
| `human posted`, `record withdraw` (§11.2; not in the PRD list, decision M2-24) | `outbox.posted` (H); `outbox.withdrawn` |
| `wf lesson add`, `wf correction add` | `lesson.added`, `correction.added` |
| `wf board` | none, or `record.repaired` (§2.3 step 2); re-renders |
| `wf reconcile`, `wf score`, `wf eval` | none, `score.written`, none |

### 11.1 Brief fields

The brief is rendered from the events and the config snapshot only, so the same inputs give the
same bytes (T11 snapshot test). It holds, in this order: task id and title; flow, stage id and
position (`stage <n> of <m>`); attempt; round; level (or `none`) and the active gates, with the gate
after this stage marked; goal; acceptance criteria; output; repos with worktree and branch; staging
folder path for this attempt; the stage skill path; the output contract (required and optional
outputs, handoff fields, checks, `read_only`); session mode and budget; authority; the handoff of
the previous attempt or stage; answered questions; open corrections; the report format
(`Status`, `Done`, `Next`).

### 11.2 Gaps in the PRD command list

The PRD command list has no command for starting a stage, cancel, retype, reopen, ship, rounds,
questions or notes. T06 adds them.

**Decided 2026-12-07 (G1 decision 5), for M1:** the CLI has nine verbs. G2 approves the final list.
The spec is written in events, so a later change to the verbs does not change it.

| Verb | Covers |
|---|---|
| `init` | set up `.flowbook/` and the records folder |
| `check` | the invariants in §10, plus `--live` for what `reconcile` does (§8.7) |
| `task` | `new`, `show`, `status` (§8.8), `ship`, `round`, `close`, `cancel` (a request, from agents) |
| `stage` | `start` (prints the brief, §11.1), `done` (requests the gate if active), `block`, `unblock`, `abort` |
| `record` | `evidence`, `note`, `question`, `answer` (relayed, manager only; decision M2-7), `correction`, `lesson`, `raise`, `draft` and `withdraw` (outbox) |
| `render` | `task`, `board`, `score`, `outbox` |
| `eval` | `static`, `scenario` |
| `sync` | push the records history when `records.remote` is set |
| `human` | every human-only action (§7.1): `approve`, `changes` or `back` a gate, `lower`, `post`, `posted`, `cancel`, `retype`, `reopen`, `criteria`, `migrate`, `supersede`, `answer` |

The subcommands `task status`, `stage block`, `stage unblock`, `stage abort`, `human supersede`
and `human answer` go beyond PRD-change item 9; they are added so every event in §3.4 has a
command, and are part of the list G2 approves. One verb, `human`, holds every human-only action,
so a client hook denies one command pattern.
**Decided 2026-12-17 (decision M2-1):** the hook lets a `human` call through only when it gives
one `--code` with a plain, non-empty value, because the code is the proof and the manager may
type a code the human relayed (§7.3 point 3); it denies every other `human` call in agent
sessions, except a request for help (`-h`, `--help`).
**Decided 2026-12-20 (decision M2-9):** the client hooks are a guard against mistakes and plain
attempts, not a barrier against an agent that works to get around them (§7.4).
The table above in §11 maps the PRD's commands to events; T06 maps them onto these verbs.

## Appendix A. Hash-chain test vector

Three events, sealed with §3.2 and §3.3. Each is one line on disk. They assume a project with
the default L1 to L3 levels and a flow `task` whose first stage id is `understand` (the default
flow lists are not in this spec, §6.1). Under that config they fold legally: create, assign,
start (§8.2). All fields of §3.4 are present.

```text
{"actor":{"id":"mgr","kind":"manager"},"channel":"agent","data":{"config_version":"cfg-1","criteria":["Spec covers the six topics"],"flow":"task","goal":"Write the Flowbook spec","level":{"chosen":"L2","proposed":"L2","reason":"docs, many readers"},"links":[],"output":"docs/spec.md","repos":[{"base":"690d412aebda869566a14730fd0e7fcfdbaa236a","branch":"t01-spec","id":"repo","path":"/src/repo","target":"main","worktree":"/src/wt/t01"}],"title":"Write the spec"},"hash":"14ebddddba72ea8f4cc991f71dce65767163bdfd054c1880215c50160063f54e","prev":"0000000000000000000000000000000000000000000000000000000000000000","seq":1,"task":"T01","ts":"2026-12-07T09:00:00Z","type":"task.created","v":1}
{"actor":{"id":"mgr","kind":"manager"},"channel":"agent","data":{"session":"continue","worker":"fb-t01"},"hash":"40b8d0e05e9e78fce6b717005b9292eae676ecf72bf70859dd29ef86e1b46893","prev":"14ebddddba72ea8f4cc991f71dce65767163bdfd054c1880215c50160063f54e","seq":2,"task":"T01","ts":"2026-12-07T09:01:00Z","type":"task.assigned","v":1}
{"actor":{"id":"fb-t01","kind":"worker"},"channel":"agent","data":{"attempt":1,"round":1,"session":"continue","stage":"understand","stamp":{"repo":"526e171498e7234f1eadcdbd7233ee3c6b9248dc"},"worker":"fb-t01"},"hash":"5d57dd444fe8d9999c271930162445de9ec7685fcbce2bc06b2662f10de36159","prev":"40b8d0e05e9e78fce6b717005b9292eae676ecf72bf70859dd29ef86e1b46893","seq":3,"task":"T01","ts":"2026-12-07T09:05:00Z","type":"stage.started","v":1}
```

Changing `attempt` to 2 in the third line makes verification fail at `seq` 3.
