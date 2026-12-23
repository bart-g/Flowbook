---
name: investigate
description: Second stage of the bug flow. Find the root cause and prove it.
---

# Stage: investigate

Find out why the bug happens. Do not fix it yet. The worker protocol says how to get the brief, ask,
record and end the stage. For every change to the task record, use the CLI.

## Output contract

- `context.md`: required. The facts so far, plus the root cause.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

Each stage has its own folder, so write a complete new `context.md`: start from the one the
`understand` stage wrote, correct it where you learned more, and add the section below. This lists
it; the path starts in the task's folder, which the brief's "Previous handoff" section names:

    flowbook task show <task>

## Do

1. Follow the failing case through the code, from the input to the first wrong value or step.
2. State one cause that explains everything seen. Look for a fact that would prove it wrong.
3. Test it without changing the worktree: a debugger, a one-line call, a script or a changed copy
   in the staging folder.
4. Look for the same mistake in other places.
5. Find out why no existing test caught it.

## The root cause section

- **Root cause**: one or two sentences, with file and line.
- **Evidence**: the command or trace that shows it, with its output.
- **Ruled out**: other causes you checked, and why they are not it.
- **Reach**: what else the same cause affects.
- **Missing test**: the test that would have caught it.

"The error is gone now" is not a root cause. Nor is the place where the error shows, if the wrong
value was made somewhere else.

## If you cannot find it

Do not write a guess as a cause. Raise the level, then ask:

    flowbook record raise <task> --signal unclear_root_cause

If the CLI does not know the signal, raise to a named level as the worker protocol says. If the
level is already the highest, go straight to the question. In it, say what you know, what you ruled
out and what would settle it.

## Done when

- The cause explains every symptom in `context.md`.
- The evidence can be run again by someone else.
- The handoff's `Next` says what the fix must change, not how.
