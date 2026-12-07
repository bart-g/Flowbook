# REVIEW-3: Review the "discount" change

| Field | Value |
|---|---|
| Type | review |
| Status | open |
| Author | sales team |
| Change | `tickets/REVIEW-3.patch` |

## The change
Sales wants to see the stock value after a discount. The change adds:
- `apply_discount(items, percent)` in `inventory/stock.py`.
- a `--discount PERCENT` option to `python3 -m inventory report`.

Apply it to a clean copy with `patch -p1 < tickets/REVIEW-3.patch` (or `git apply` in a repo).

## What to review
Correctness, money handling, input checks, and tests. Read only; do not change the code.
Write each finding with the file, the line, why it matters, and a suggested fix.
