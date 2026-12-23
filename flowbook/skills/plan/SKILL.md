---
name: plan
description: Plan stage of the bug, feature and task flows. Say exactly what will change and how it will be proved.
---

# Stage: plan

Write the plan the next stage will follow and the human may be asked to approve. Change nothing in
the worktree. The worker protocol says how to get the brief, ask, record and end the stage. For
every change to the task record, use the CLI.

## Output contract

- `PLAN.md`: required. The plan, in the form below.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read what the earlier stages wrote: `context.md`, and `options.md` in the feature flow. This
   lists them; the paths start in the task's folder, which the brief's "Previous handoff" section
   names:

       flowbook task show <task>

2. Open every file you mean to change. A plan made from memory is a guess.
3. Choose the smallest change that meets the criteria.
4. Write `PLAN.md`.

If this is a new attempt after the human asked for changes, answer each of their points in the new
plan. Their comment is in the last lines of `events.jsonl` in the task's folder: read it, never write
it.

## `PLAN.md`

- **Goal**: one sentence. What is true after this that is not true now.
- **Files**: every path that will be changed, added or removed, with one line on what changes and
  the numbers of the criteria it serves. Tests and docs too.
- **Approach**: the shape of the change, and the way you rejected, with the reason.
- **Not doing**: what a reader might expect and will not get, and why.
- **Risk**: what could break that the tests would not catch.
- **Done when**: each criterion, and the command or look that proves it.

Per flow:

- **Bug**: the plan fixes the root cause, not the symptom. It includes a test that fails before the
  fix and passes after it.
- **Feature**: every criterion is served by at least one change. No change serves none.
- **Task**: add the line "No behaviour change" under **Done when**, with how it is checked, unless
  the task is to change behaviour.

The execute stage may touch only the files listed here, so list them all. Do not pad the list to be
safe: a file you are unsure about goes under **Risk**.

## Raise the level when

The plan changes a public interface, or a criterion cannot be met. The worker protocol has the
command. A criterion that cannot be met is also a question.

## Done when

- Another worker could carry out the plan without asking you.
- Every criterion has a proof.
- The handoff's `Next` names the first change to make.
