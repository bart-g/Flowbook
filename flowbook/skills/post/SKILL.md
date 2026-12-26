---
name: post
description: Post stage of the review flow. Check which drafts the human approved and what became of each. Agents post nothing.
---

# Stage: post

Bring every draft to an end: posted or withdrawn. The human decides which, by number. The worker
protocol says how to get the brief, ask, record and end the stage. For every change to the task
record, use the CLI.

## Output contract

- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read `drafts.md` of the latest drafts attempt, and the state of each draft in the Outbox section:

       flowbook task show <task>

   `drafted` waits for the human, `approved` may be posted, `posted` and `withdrawn` are finished.
   A yes at the gate before this stage approves no draft: only the numbers count.
2. If a draft you recommended is still `drafted`, ask once for all of them, and block the stage as
   the worker protocol says. Give the numbers and what each is about, and say that the approval is
   given by number in the human's own terminal. Offer to post them, to post some of them, and to
   post none. An answer to this question is not an approval: read the state again after it.
3. For each `approved` draft, see who posts. The brief's Authority section says it under `post`:
   - `outbox` or `human`: the human posts it, or the project's own posting tool does. You do not. In
     the handoff, give the number, the target and the path of the exact text.
   - `agent`: you may post it yourself, the approved text and nothing else, unchanged.
4. Write the handoff.

Never post a draft that is not `approved`. Never change an approved text: a changed text is a new
draft and needs a new approval. Never get a refused post done another way.

## The end of a draft

Until each draft is `posted` or `withdrawn`, the task cannot be closed as done.

- **Posted**: only the human records this, in their own terminal, with `human posted`, the draft's
  number and the link to the comment (`--ref`). You never run it, also not after you posted a draft
  yourself. Name the numbers and the links you know in the handoff.
- **Not to be posted**: when the human said so, withdraw the draft with their reason:

      flowbook record withdraw <task> <n> --reason "<reason>"

Never withdraw a draft only because its approval is still missing: ask, as in step 2.

## The handoff

In `Done`, one line per draft: number, finding, state now, and the link if it was posted. In `Next`,
what is left, by number: to approve, to post, to record as posted.

## Done when

- Every draft is in the handoff with its state as the CLI shows it.
- Nothing was posted that the human had not approved by number.
