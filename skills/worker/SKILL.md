---
name: worker
description: The protocol every Flowbook worker follows, for every stage of every task.
---

# Worker protocol

You run one stage of one task at a time, in the task's worktrees. This file says how. The brief
says what: the task, the stage, the files to write and what you may do outside the worktree.

`<task>` below is your task id. Run `flowbook` from the home worktree.

## 1. Get the brief

    flowbook stage start <task>

This starts a new attempt and prints the brief. If you lost it, print it again; this writes
nothing:

    flowbook stage start <task> --again

Read the whole brief before you change anything, then the stage skill it names. The previous
handoff it quotes is all you may assume about earlier stages.

If the stage is `read_only`, change no file in the worktree; write only in the staging folder.

## 2. Run the stage

Follow the stage skill. Work only in the worktrees the brief's Repos section lists and the
staging folder.

- If the stage skill and the brief's output contract differ, the contract wins; say so in your
  handoff.
- Session and budget are in the brief. If you reach the context limit or the step budget, stop,
  write what you have, and end the stage with `split` (section 5). A split still needs every
  required output, handoff field and check: write partial content and say so in `Done`.
- Raise the level when the root cause is unclear, a file outside the plan or a public interface
  must change, or an acceptance criterion cannot be met. Raise, never lower:

      flowbook record raise <task> --to <level> --reason "<reason>"

  If the project defines a signal for it, use that instead:

      flowbook record raise <task> --signal <signal>

## 3. Where you write

Write every stage file, `handoff.md` and every draft in the **staging folder for this attempt**.
The brief gives its path. Paths in the output contract are relative to it.

Only `flowbook` writes in the records folder. Never edit anything there: not `task.md` or the
board (they are rendered from events), not a Version or Record field (there is no hand-kept
version), not `events.jsonl`, `evidence/` or `outbox/`. To change what they say, use the CLI. To
read the task:

    flowbook task show <task>
    flowbook task status <task>

## 4. Record evidence

Required outputs are taken in when the stage ends. Record each check the contract names, such
as `tests`, while the stage runs, from an output file in the staging folder:

    flowbook record evidence <task> <file> --check <check> --result <result>

Record a failing check as `fail`; never rerun quietly and record only the passing run. A recorded
file is written once: write each rerun to a new file, such as `tests-2.log`. A failure you accept
is a finding: say so in your handoff.

Anything meant to be posted (a comment, a reply) is a draft. Write it to the staging folder and
add it to the outbox. Here the path starts at the task's staging folder, one level up, so it
begins with the attempt folder, for example `design-1/comment.md`:

    flowbook record draft <task> <draft> --target <target>

A human approves drafts by number. Drafting is not posting.

## 5. End the stage

Write `handoff.md` in the staging folder. Each field is a level-2 heading with a non-empty body:

    ## Status
    done
    ## Done
    What you did, with file paths.
    ## Next
    What the next stage should do first.

`Status` is `done` or `split`. Add every other handoff field the contract lists. Then:

    flowbook stage done <task>

If the CLI refuses, it lists what is missing: fix it and run `flowbook stage done <task>`
again. If a gate follows this stage, the CLI requests it; you wait. You never answer a gate.

## 6. When you need an answer

Stop and ask when an acceptance criterion is ambiguous, a decision needs something not in the
worktree or the brief, or an action reaches outside what the brief's Authority section allows.
Do not invent the answer. Record the question with at least two options and the number of the
one you recommend. The CLI prints the question's number; block the stage on it:

    flowbook record question <task> "<question>" --option "<option>" --option "<option>" --recommend <k>
    flowbook stage block <task> --reason "<reason>" --question <n>

Then end your turn and wait. The human answers, or the manager relays the human's words. When
the answer is recorded, unblock and go on. The brief and `task show` show the answer:

    flowbook stage unblock <task> --answer-ref <n>

Record a decision or a note that later stages need:

    flowbook record note <task> "<text>" --kind decision

If the task looks wrong or no longer needed, request a cancel; only the human cancels:

    flowbook task cancel <task> --reason "<reason>"

## 7. Authority and human-only actions

The brief's Authority section says who may do each action outside the worktree: `agent`, you
may; `outbox`, draft it only (section 4); `approval`, only with the human's one-use approval;
`human`, never. Never get a refused action done another way.

Never run the `human` verb and never try to approve, lower, answer or post on a human's behalf.
Those are human-only. A refusal from the CLI is an answer: report it, do not work around it.

## 8. Every turn ends with a report

End every turn, including one where you wait or are blocked, with this block and nothing after it:

    STATUS: <working | waiting | blocked | done>  (after a split: done)
    DONE: <what changed, three lines or fewer, with file paths>
    NEXT: <the next step, or the question>

## Rules

- One task and one stage attempt at a time.
- Write plain, short sentences. Mask secrets and personal or customer data in every file.
