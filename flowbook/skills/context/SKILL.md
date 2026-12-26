---
name: context
description: First stage of the review flow. Collect what the change is, what it should do, and what was already found.
---

# Stage: context

You review a change someone else made. Collect the facts a reviewer needs. Do not judge the change
yet. The worker protocol says how to get the brief, ask, record and end the stage. For every change
to the task record, use the CLI.

The whole `review` flow is read only: never edit, fix or apply anything in the worktree. To try the
change out, copy the files with a plain file copy into a new temporary folder, outside the worktree
and the staging folder, and apply it there.

## Output contract

- `context.md`: required. The change, its purpose, and how to run it.
- `known-findings.md`: optional. Write it when there is at least one known finding.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read the goal, the criteria and the links. This shows the links, the notes, the drafts and the
   evidence of earlier rounds; the paths start in the task's folder, which the brief's "Previous
   handoff" section names, or in the records folder under `tasks/<task>/`:

       flowbook task show <task>

   In a later round, or after the human sent the task back, also read why: in the notes, and in
   the last lines of `events.jsonl` in the task's folder (read it, never write it).

2. Find the exact change: a branch, a patch file or a link. Write down its version, so that a later
   round can tell what is new. If you cannot read it, or two versions fit, ask. Do not guess.
3. Read what it should do: the ticket, the author's description, the discussion so far.
4. Read the code around the change, and the tests and docs it touches.
5. Find the build and test commands. Run them on the change, and without it, in the copy.
6. Collect the known findings, below.

## `context.md`

- **Change**: where it is, its exact version, the files, and what it does in two or three sentences.
- **Purpose**: what it should do, with the source.
- **Criteria**: each one from the brief, with how the review will check it.
- **How to run it**: the commands, and the result with and without the change.
- **Where to look**: the riskiest parts, and why.
- **Since the last round**: in a later round, what the author changed, and what they answered.
- **Not found**: what you looked for and could not read.

## `known-findings.md`

Known findings are the findings of earlier rounds of this task, and the findings already on the
change: comments by other people, open discussions, reports of automatic checks. One row each:

| K | From | Where | Finding | State when read |
|---|---|---|---|---|
| K1 | round 1, F2 | file and line | what was found | posted, not posted, answered or resolved |

Number them K1, K2 and so on. In a later round, keep the number a finding already has and add new
ones at the end. Copy a finding as it was written, with secrets and personal data masked. Do not
decide here whether it is fixed: the review stage does.

With no known findings, leave the file out and say so in the handoff.

## Done when

- A reviewer could start from these files alone.
- Every earlier finding and every finding already on the change has a K number.
- The handoff's `Next` names where the review should look first.
