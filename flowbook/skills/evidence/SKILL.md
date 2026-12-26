---
name: evidence
description: Last stage of every default flow. List the evidence and the result of each criterion.
---

# Stage: evidence

Close the record, so that someone can check this task later without you. The worker protocol says how
to get the brief, ask, record and end the stage. For every change to the task record, use the CLI.

## Output contract

- `EVIDENCE.md`: required. The result of each criterion, and an index of the evidence.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. List what the task holds. The paths start in the task's folder, which the brief's "Previous
   handoff" section names:

       flowbook task show <task>

2. Open each file you will name. Do not list a file from memory.
3. If the brief's Authority section says `agent` for an action that takes the change out of the
   worktree, and the human has approved the last gate, do that action now, and only that one. Use
   the text in `change-request.md`. For `human`, leave it: say in `Next` that it waits for the human.
4. Write `EVIDENCE.md`.

Do not edit any file of the change, not even a small one. The human approved this exact content; a
change makes the approval and the tests stale. If you find a mistake, write it down and tell the
human.

## `EVIDENCE.md`

**Criteria**, one row each, word for word from the brief:

| # | Criterion | Result | Proof |
|---|---|---|---|
| 1 | the text | met, not met or not checked | the evidence file, and where in it |

**Files**, one row each: the path as the task shows it, and one line on what it holds. Of several
attempts, name the one that counts.

**Not done**: findings left open, accepted failures, follow-up work. Or "none".

**Change request**: its link, or "not opened yet".

In the `review` flow, step 3 does not apply: the change is not yours. Under **Change request** give
the link and the version you reviewed, and add **Drafts**, one row each: number, finding, state as
the task shows it now, and the link if it was posted. A draft that is still `drafted` or `approved`
belongs under **Not done** too.

"Met" needs a proof in the evidence. "It should work" is "not checked".

## Done when

- Every criterion has a result and a proof, or says why it has none.
- Every file named exists.
- The handoff's `Next` says what the human still has to do.
