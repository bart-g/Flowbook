# Brief: T7 — Add a CSV export

Stage: feature · plan (stage 2 of 5)
Attempt: 2
Round: 1
Level: L2 · active gates: plan (the gate after this stage), ship ("Ship it")

## Goal

Users can export the stock list as CSV.

## Acceptance criteria

1. The export has one row per item.
2. The header names every column.

## Output

Code and tests in the home repo.

## Repos

- home (home repo): branch t7-export, worktree /work/home

## Staging folder for this attempt

/work/home/.flowbook/staging/T7/plan-2/

Write your stage files, `handoff.md` and outbox drafts here. Never edit the records folder: only
`flowbook` writes there.

Paths: `flowbook record evidence` reads its file path from this folder. `flowbook record draft`
reads its path from the task's staging folder, one level up, so the path starts with this
folder's own name, for example `<stage>-<attempt>/comment.md`.

## Stage skill

skills/plan/SKILL.md, found under .flowbook/ in the main checkout, else in the flowbook package. A project file .flowbook/skills/plan/SKILL.md wins over it.

## Output contract

Outputs (write them in the staging folder):
- PLAN.md: required, must not be empty; kept in this attempt's evidence folder
- plan.md: optional; kept at the task root

Handoff fields: write handoff.md in the staging folder, one level-2 heading per field, each with a non-empty body: Status, Done, Next, Acceptance criteria.

Status is done or split. A stage that needs an answer does not end: ask the question and block the stage.

Checks to record with a pass or fail result before stage done: lint.

Read only: yes. Do not change the worktree: the stamp at stage done must equal the stamp at stage start.

## Session and budget

Session: fresh
Budget: context 50%, steps 12. When you reach a budget, stop: write what you have and end the stage with Status split.

## Authority

- commit: human — only the human does this; do not do it.
- push: agent — you may do it.
- open a change request: human — only the human does this; do not do it.
- post: outbox — draft it in the outbox; the human approves it by number before it is posted.
- paid build: approval — each run needs a one-use approval from the human; ask first.

## Previous handoff

From plan attempt 1. Full file: tasks/T7/evidence/plan-1/handoff.md in the records folder (.flowbook/records, in the main checkout).

Done: Wrote half of the plan.
Next: Finish the test part of the plan.

## Answered questions

- Q1: Keep the old column order? — Yes, keep it.

## Open corrections

- 2026-12-01: Wrote to the records -> Write only to the staging folder

## Report format

End every turn with this report:

    STATUS: <working, waiting, blocked or done>
    DONE: <what changed, three lines or fewer, with file paths>
    NEXT: <the next step, or the question>
