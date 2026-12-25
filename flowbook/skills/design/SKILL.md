---
name: design
description: Second stage of the feature flow. Compare at least two ways to build it and recommend one.
---

# Stage: design

Choose the shape of the solution before anyone plans files. Write no code in the worktree. The
worker protocol says how to get the brief, ask, record and end the stage. For every change to the
task record, use the CLI.

## Output contract

- `options.md`: required. At least two options and one recommendation.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read `context.md` from the `understand` stage. This lists it; the path starts in the task's
   folder, which the brief's "Previous handoff" section names:

       flowbook task show <task>

2. Write at least two options that really differ. One is always the smallest thing that satisfies
   the criteria.
3. Check each option against every criterion and against how the project already does such things.
4. Recommend one.

## `options.md`

For each option:

- **What**: the idea in two or three sentences. A small sketch if it helps.
- **Criteria**: which it meets, and any it meets only in part.
- **Cost**: the size of the change, new dependencies, what must be kept up later.
- **Risk**: what could go wrong, and how hard it is to undo.

Then:

- **Recommendation**: one option, with the reason.
- **Not chosen**: one line for each other option.
- **Public interfaces**: each one that changes, or "none".
- **Values to check**: exact values the result must match (names, formats, texts, sizes), or
  "none". The review stage checks them.

## Decide or ask

The choice is yours when the options differ only inside the code. Record it, so later stages see
it:

    flowbook record note <task> "<text>" --kind decision

Ask, with your recommendation, when the options differ in something the human will notice: what
users see, a public interface, stored data, a new dependency, a running cost.

If the option you recommend changes a public interface, raise the level:

    flowbook record raise <task> --signal public_api_change

If the CLI does not know the signal, raise to a named level as the worker protocol says.

## Done when

- A reader can see why the chosen option wins without asking you.
- The handoff's `Next` names the chosen option.
