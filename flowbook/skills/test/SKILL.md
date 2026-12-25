---
name: test
description: Test stage of the bug, feature and task flows. Prove the change on the final content and record the result.
---

# Stage: test

Prove that the change works, on exactly the content that was reviewed. Do not fix anything here:
this stage is read only. The worker protocol says how to get the brief, ask, record and end the
stage. For every change to the task record, use the CLI.

## Output contract

- check `tests`: required. Recorded with `pass` or `fail`, from a file with the full output.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read "Done when" in `PLAN.md`. This lists it; the path starts in the task's folder, which
   the brief's "Previous handoff" section names:

       flowbook task show <task>

2. Run the proof that fits the kind of change:
   - **Code**: the project's whole test suite, not only the new tests.
   - **Tooling**: run the tool the way its users run it, with a good and a bad input.
   - **Docs**: run each command and open each link the change touches; check each claim against the
     code.
3. Save the full output in the staging folder, for example `tests-1.log`. Put the exact command at
   the top and its exit status at the end.
4. Record it:

       flowbook record evidence <task> <file> --check tests --result <result>

5. Prove each criterion the suite does not cover. Write what you ran and what you saw to
   `checks.md`, with one line per criterion, and record it:

       flowbook record evidence <task> <file>

The result is `pass` only if the command ended well and every test that should run did run. Read the
counts: a suite that found no tests did not pass.

If running the tests writes files that the repository does not ignore, remove them before you end
the stage. The CLI refuses a read-only stage that changed the worktree.

## When it fails

Record `fail`, from the file that shows it. Then find out why:

- **The change is wrong**: do not touch the code. End the stage; the check may be `fail`. In `Next`,
  ask for the task to go back to `execute`, and name the failure. The human can send it back at the
  next gate.
- **It failed before the change too**: show that with the baseline in `context.md`. It is still a
  finding: name it in the handoff. The task cannot be finished while the last result is `fail`, so
  ask the human what to do.
- **It passes only sometimes**: that is a failure. Keep every log. Say how often it failed.

Never leave out, skip or loosen a test to get a `pass`.

## Done when

- The `tests` check is recorded from the full output.
- Every criterion has a proof, or a line that says it has none.
- The handoff's `Done` gives the command, the exit status and the counts.
