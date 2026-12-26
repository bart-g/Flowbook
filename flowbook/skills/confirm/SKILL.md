---
name: confirm
description: Confirm stage of the bug, feature and task flows. Write the change request text and make the case for shipping.
---

# Stage: confirm

Put the finished change in front of the human in a form they can decide on. The worker protocol says
how to get the brief, ask, record and end the stage. For every change to the task record, use the
CLI.

## Output contract

- `change-request.md`: required. The text of the change request, ready to use.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read the plan, the findings and the test results. This lists them; the paths start in
   the task's folder, which the brief's "Previous handoff" section names:

       flowbook task show <task>

2. Compare the diff with the plan once more. The text must describe what is there, not what was
   planned.
3. Write `change-request.md`. In a later attempt or round, answer the human's comment too. It is in
   the last lines of `events.jsonl` in the task's folder: read it, never write it.
4. Optional: write `walkthrough.md`, at most 60 lines, for a change that is hard to follow from the
   diff: the order to read the files in, and what to look at in each.

## `change-request.md`

The first line is the title. Then:

- **What**: what changes for someone who uses it. Two or three sentences.
- **Why**: the problem; for a bug, the root cause.
- **How**: the approach, and anything a reviewer would not expect.
- **Tests**: the command, the result and the counts.
- **Criteria**: each one, with met or not met.
- **Open**: findings not fixed, with the reason; risks; what comes later. Or "none".
- **Links**: the ticket and other links from the task.

Write for a reader who does not know this workflow: no stage names, no paths in the staging or
records folder. If the project has its own form for this text, use that form and keep these facts.

## Nothing leaves in this stage

Do not publish the change, whatever the brief's Authority section says. The human decides at the
gate first.

Write a comment for the ticket only if the goal, the output or a criterion asks for one. It is a
draft:

    flowbook record draft <task> <draft> --target <target>

A recorded draft cannot be edited. If it is wrong, withdraw it and record a new one. The task cannot
close while a draft is neither posted nor withdrawn:

    flowbook record withdraw <task> <n> --reason "<reason>"

## The handoff

The human reads it at the gate. `Next` says what you recommend: ship, or go back, to which stage
and why. If a check failed or a criterion is not met, that comes first.

## Done when

- Each statement in `change-request.md` can be found in the diff or the evidence.
- Nothing that speaks against shipping is left out.
