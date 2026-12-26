---
name: drafts
description: Drafts stage of the review flow. Turn the findings into numbered drafts in the outbox. Nothing is posted.
---

# Stage: drafts

Write the comments the human may post, one numbered draft each. You post nothing. The worker
protocol says how to get the brief, ask, record and end the stage. For every change to the task
record, use the CLI.

## Output contract

- `drafts.md`: required. The list of drafts, by number.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read `findings.md` of the latest review attempt, and `known-findings.md` if there is one. This
   lists them; the paths start in the task's folder, which the brief's "Previous handoff" section
   names:

       flowbook task show <task>

   Read also the human's comment at the last gate. It is in the last lines of `events.jsonl` in the
   task's folder: read it, never write it. Draft nothing the human dropped there.
2. Write one file per comment in the staging folder, for example `f1.md`.
3. Add each file to the outbox. The path begins with the attempt folder, for example
   `drafts-1/f1.md`. The CLI prints the draft's number:

       flowbook record draft <task> <draft> --target <target>

   The target is the kind of place, for example `change-request-comment`. If the comment belongs to
   one file and line, name them in the first line of its text.
4. Write `drafts.md` with the numbers the CLI gave.

## One draft

- One finding per draft, so that the human can pick. One more draft may hold the overall answer.
- Say what is wrong, when it shows, why it matters, and what you would do.
- Say whether it is a bug or a preference.
- For a known finding that is still open, write a reply that points to the earlier comment, not a new
  finding. If this task has a draft for it that was never posted, keep that draft. A fixed one needs
  no draft; withdraw its old one if it was never posted.
- Write to the author, politely and briefly. The text must stand alone: no F or K numbers, no stage
  names, no paths of the staging or records folder, no secrets.

## `drafts.md`

| Draft | Finding | Target | Weight | Replaces |
|---|---|---|---|---|
| the number from the CLI | F1 or K1 | where it would go | must fix, should fix or note | an earlier draft number, or "-" |

Under the table, list the findings that have no draft, each with the reason. If there is nothing to
post at all, say so here, and add no draft.

## A later attempt or round

A draft in the outbox does not change, and its number is never used again. To change a text, write a
new file, add it as a new draft, and fill in "Replaces". Leave the drafts that are still right as
they are, and list them again. Withdraw each draft you replaced, so that nobody approves it:

    flowbook record withdraw <task> <n> --reason "<reason>"

Do not withdraw a draft that is already `approved`: the human chose it. Name it in the handoff.

## Done when

- Every finding has a draft or a reason.
- Every number in `drafts.md` is in the outbox with the same text.
- The handoff's `Next` gives the numbers you recommend to post, and the numbers you withdrew.
