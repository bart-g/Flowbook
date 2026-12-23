---
name: execute
description: Execute stage of the bug, feature and task flows. Make the planned change and nothing else.
---

# Stage: execute

Carry out the plan. This is the only stage of the flow that changes the worktree, so leave it in the
state you want reviewed. The worker protocol says how to get the brief, ask, record and end the
stage. For every change to the task record, use the CLI.

## Output contract

- `handoff.md`: required. Fields as the brief lists them.
- Read only: no. The change itself is the output. It stays in the worktree.

## Do

1. Read `PLAN.md`. This lists it; the path starts in the task's folder, which the brief's "Previous
   handoff" section names:

       flowbook task show <task>

   In a later round, or after the human sent the task back, also read why: the notes, the review
   findings, and the human's comment or the reason for the round. Those two are in the last lines of
   `events.jsonl` in the task's folder: read it, never write it.

2. Tests first where there is code: write the test, see it fail for the right reason, then make it
   pass. For a bug, that is the test the plan names.
3. Make the change, in the style of the code around it.
4. Update the docs and examples that the change makes untrue.
5. Run the project's build and tests. Fix what you broke.
6. Read your whole diff as a stranger would, before you end the stage. The review stage is read
   only: a mistake you leave here can be fixed only if the human sends the task back.
7. Remove what you added only to find your way: debug output, dead code, temporary files.

## Stay inside the plan

Change only the files `PLAN.md` lists. If another file must change, raise the level first, then
change it, and name the file and the reason in the handoff:

    flowbook record raise <task> --signal file_outside_plan

If the CLI does not know the signal, raise to a named level as the worker protocol says. If the
level is already the highest, record a note with the file and the reason instead:

    flowbook record note <task> "<text>"

If the plan itself is wrong, stop and ask. Do not carry out a different plan.

Things you notice that are not part of the task go in the handoff, not in the diff.

## Leave the change in the worktree

What may leave the worktree is in the brief's Authority section. Whatever it says, nothing leaves in
this stage: the review, the tests and the last gate come first.

## Done when

- Every file in the plan is changed, or the handoff says why not.
- The tests pass, or the handoff names each failure and why it stays.
- The handoff's `Done` lists the changed files; its `Next` says where a reviewer should look
  hardest.
