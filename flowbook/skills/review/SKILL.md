---
name: review
description: Review stage of every default flow. Read the change as a stranger and write down every finding; fix nothing.
---

# Stage: review

Read the change as someone who did not write it. In the `review` flow it is someone else's change;
in the other flows it is the one this task made. You find; you do not fix: this stage is read only.
The worker protocol says how to get the brief, ask, record and end the stage. For every change to the
task record, use the CLI.

## Output contract

- `review-findings.md`: required in the other flows. Every finding with its result, or "No
  findings" and what you checked.
- `findings.md`: required in the `review` flow. The same, for someone else's change.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

In the `review` flow, do "Someone else's change" below in place of steps 1 and 2.

1. Read `PLAN.md` and, in the feature flow, `options.md`. This lists them; the paths start in the
   task's folder, which the brief's "Previous handoff" section names:

       flowbook task show <task>

2. Save the whole change as `diff.patch` in the staging folder, as extra evidence: everything not
   committed, new files included, and the task's own commits if there are any. Do not change what is
   staged in the repository.
3. Read the diff from start to end, then the code around each part of it. If you can start a helper
   with a fresh view, give it the diff and the criteria, not your opinion.
4. Write each finding down as you see it.

## Look for

- **Right**: does it do what each criterion says? Empty, large and wrong input? Errors?
- **Root cause** (bug): does it fix the cause, or hide the symptom?
- **Values** (feature): does it match every line under "Values to check" in `options.md`?
- **Same behaviour** (task): is anything different that should not be?
- **Plan**: is every planned file done? Is there any file that is not in the plan?
- **Tests**: would they fail if the change were wrong?
- **Safety**: secrets, personal data, unchecked input, rights.
- **Clear**: names, dead code, docs that are no longer true.

## Someone else's change (`review` flow)

- Read `context.md` and, if there is one, `known-findings.md` of the latest context attempt. The
  command in step 1 lists them. Read the change at the version `context.md` names.
- To run or try it, use a copy in a new temporary folder. Never apply it in the worktree.
- First go through the known findings. Mark each K number "fixed" or "still open", with the file and
  line that shows it. Never raise one again as new, also not in other words. A new problem in the
  same place is a new finding that names the K number.
- Then number the new findings F1, F2 and so on. In a later round, go on after the highest F number.
- Under Result, write what you would do about it. Say if it is a bug or only a preference.
- Read "Look for" without the lines for the other flows.
- A gate follows this stage. The human picks there what goes on to the drafts, so you raise no level
  and send nothing back. In `Next`, say which findings you would post.

`findings.md` has a table "Known findings" (K, Where, Result) and a table "New findings" with the
columns below. Leave out the first one if there are none.

## `review-findings.md`

One row per finding:

| # | Where | Finding | Weight | Result |
|---|---|---|---|---|
| 1 | file and line | what is wrong, and when it shows | must fix, should fix or note | to fix, or "not fixed, because ..." |

Under the table, name what you checked and found good. In a later attempt or round, list the
earlier findings first, each with "fixed" or "still open", and answer the human's comment. It is
in the last lines of `events.jsonl` in the task's folder: read it, never write it.

## A finding that must be fixed (not in the `review` flow)

You cannot fix it here, and you may not hide it. The human can send the task back to `execute` at a
gate after this stage. The brief's Level line marks it with "the gate after this stage".

- The line marks one: end the stage. In `Next`, ask for the task to go back to `execute`,
  with the numbers of the findings.
- It marks none: raise to the lowest level that has one, with the finding as the reason. If you do
  not know which level that is, ask.

      flowbook record raise <task> --to <level> --reason "<reason>"

Do not raise for "should fix" or "note". They go to the human with the rest at the next gate.

## Done when

- Every part of the diff was read.
- Every finding has a result, and every known finding is marked.
- The handoff's `Next` says "go on", or "back to execute" with the numbers. In the `review` flow it
  names the findings to post.
