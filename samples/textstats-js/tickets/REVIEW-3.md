# REVIEW-3: Review the "longest words" change

| Field | Value |
|---|---|
| Type | review |
| Status | open |
| Author | editor team |
| Change | `tickets/REVIEW-3.patch` |

## The change
Editors want to spot long words that may be hard to read. The change adds:
- `longestWords(text, n)` in `src/textstats.js`.
- a `--longest N` option to the command line.

Apply it to a clean copy with `patch -p1 < tickets/REVIEW-3.patch` (or `git apply` in a repo).

## What to review
Correctness against the function's own docs, input checks, and tests. Read only; do not change
the code. Write each finding with the file, the line, why it matters, and a suggested fix.
