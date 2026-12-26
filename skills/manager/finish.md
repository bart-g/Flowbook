# Finishing a task

Read this when a task's flow is at its end, when a finished task gets feedback, or when a task must
stop early. `SKILL.md` still holds: you approve nothing, and a refusal is an answer.

    flowbook task status <task>
    flowbook task show <task>

The first line says where the task is: its state, and `cursor at end` after the last stage.

## 1. Publish the change

State `ready`, cursor at end. Who may commit, push and open the change request is the project's
authority setting. With `human`, the default, tell the human:

- the worktree and the branch;
- the path of `change-request.md`, the text to use, from the evidence list;
- that the files must stay exactly as they are: any edit makes the approval and the tests stale.

Then wait for their link. With `agent`, the worker did it in the last stage, and `EVIDENCE.md` has
the link. A task with nothing to publish skips to section 3.

Drafts for posting are approved by number. The human does this in their own terminal:
`flowbook human post <task> <numbers>`. An approval posts nothing. After an approved draft is posted,
the human records where, also in their own terminal:
`flowbook human posted <task> <n> --ref <ref>`. Never record that on your own word.

When the human does not want a draft, or it must change, withdraw it. A changed draft gets a new number:

    flowbook record withdraw <task> <n> --reason "<reason>"

## 2. Ship

When the change request is open:

    flowbook task ship <task> --link change-request=<ref>

For a `review` task, "open" means that the human posted the drafts they picked, and the link is the
reviewed change. Of section 1, only the last paragraph applies.

The task is now `shipped`: it waits for its review, or in the `review` flow for the author. Stop the
worker (`backend.md`). Keep the worktree and the branch.

If the CLI refuses, it names the reason:

- **A check failed, is missing or is stale**, or **the content is not what the last gate approved**:
  the worktree changed. Show the human what changed. If they put it back, ship again. Never undo or
  edit it yourself.
- **The project config changed**: only the human can move the task to the new config, in their own
  terminal: `flowbook human migrate <task> --reason "<reason>"`.

## 3. Close

Close a shipped task when the human says the change was accepted. Close an unpublished task when the
human says it is finished. Do it before anyone removes the worktree: the CLI compares its content.

    flowbook task close <task> --reason "<reason>"

It refuses while a gate, a question or a draft is open; tell the human which. A draft is open until
it is posted or withdrawn (section 1). If the worktree changed since the ship, start a round
(section 4) or ask the human to put it back.

Then stop the worker if it still runs, draw the board again, and tell the human that the worktree and
the branch are free to remove. Do not remove them yourself.

    flowbook render board

## 4. A follow-up round

A shipped task gets feedback that needs a change:

    flowbook task round <task> --reason "<reason>" --source "<source>"
    flowbook record note <task> "<text>"

`<reason>` is the feedback in short; `<source>` is where it came from. The note holds the feedback
word for word: the brief does not show the reason, and the worker finds the note in the task.
If the worktree, branch or base is new, add `--repo` with all its fields, as in `task new`.

For a `review` task the feedback is the author's new version or answer. The worker cannot bring the
new version into the worktree, so ask the human to do it before you start the round.

The task is `ready` again at the flow's entry stage (`context` in the `review` flow, `execute` in the
other default flows), and every active gate from there on applies again. Dispatch as in `SKILL.md`
section 3. The worker is gone, so start a new one in the same worktree. When the round reaches the
end, start again at section 1.

If the feedback asks for something the criteria do not cover, ask the human first: a new task, or new
criteria. The human changes criteria in their own terminal:
`flowbook human criteria <task> --criteria "<criterion>" --reason "<reason>"`.

## 5. After it is closed

- **Same goal, not finished after all**: the human reopens it in their own terminal:
  `flowbook human reopen <task> --reason "<reason>"`. If the change was already accepted, it needs a
  new worktree and branch: add `--repo` with all its fields, as in `task new`.
- **New goal**: create a new task, with `--follows <task>` added to the command in `SKILL.md`.

## 6. Stop early

You may only ask for a cancel; it changes no state:

    flowbook task cancel <task> --reason "<reason>"

Tell the human why. They cancel in their own terminal:
`flowbook human cancel <task> --reason "<reason>"`. If another task replaces this one, they use, in
their own terminal: `flowbook human supersede <task> <other-task> --reason "<reason>"`.

When the state is `closed`, stop the worker after its turn ends. Evidence and drafts stay on disk, and
so do the worktree and the branch. Say what is left in the worktree.
