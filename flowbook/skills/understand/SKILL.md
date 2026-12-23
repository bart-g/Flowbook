---
name: understand
description: First stage of the bug, feature and task flows. Collect the facts and settle what done means.
---

# Stage: understand

Find out what is asked and what is true today. Change nothing. The worker protocol says how to get
the brief, ask, record and end the stage; this file says what this stage adds. For every change to
the task record, use the CLI.

## Output contract

- `context.md`: required. Facts, with where each one comes from.
- `handoff.md`: required. Fields as the brief lists them.
- Read only: yes.

## Do

1. Read the goal, the criteria and every link in the brief and in the task:

       flowbook task show <task>

2. Read the code, tests and docs the task touches. Find the project's own build and test commands.
   Run the tests once, so that you know what already fails.
3. Do the part for your flow, below.
4. Write `context.md`.

**Bug.** Reproduce it first. Write the exact steps or command, what you saw and what was expected.
If you cannot reproduce it, say so plainly and list what you tried.

**Feature.** Say for each criterion how it can be tested. Note the existing code and patterns the
feature should fit.

**Task** (a chore, refactor, docs, tooling, a dependency update). Say what must stay the same. For
a dependency update, read the changelog of every major version it crosses, not only the last
release. Name the advisory that caused it, if there is one, and the version that fixes it.

## `context.md`

Write it for a worker who starts here with no other knowledge:

- **Asked**: the goal in one or two sentences.
- **Facts**: one per line, each with a file and line, a link or a command.
- **Criteria**: each one, numbered as in the brief, with how it will be checked.
- **Baseline**: the build and test commands, and their result today.
- **Sources**: what you read, and what you looked for and did not find.
- **Open questions**: or "none".

Quote only the log lines that matter, with secrets and personal data masked. Mark a guess as a
guess.

## Ask when

A criterion that cannot be tested, or can be read in two ways, is a question, not a criterion. Ask
it now, as the worker protocol says. Do not choose a reading yourself.

## Done when

- Every criterion has a way to check it, or an answered question.
- A new worker could go on from `context.md` alone.
- The handoff's `Next` names the first thing the next stage should look at.
