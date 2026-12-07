# BUG-1: Items exactly at their reorder level are not listed for reorder

| Field | Value |
|---|---|
| Type | bug |
| Status | open |
| Reported by | warehouse team |

## What happens
The report leaves out items whose quantity is equal to their reorder level.
In `data/sample.csv`, `A-101 Red pen` has quantity 10 and reorder level 10.
It is missing from the "Reorder:" list.

## What should happen
The docs for `needs_reorder` say: "items whose quantity is at or below their reorder level".
An item with quantity 10 and reorder level 10 must be listed.

## Steps to reproduce
```
python3 -m inventory report data/sample.csv
```
Expected: the "Reorder:" list has A-101, B-200 and C-300.
Actual: the "Reorder:" list has only B-200 and C-300.

## Done when
- The report lists items at their reorder level.
- A test covers an item whose quantity equals its reorder level.
- All tests pass: `python3 -m unittest discover -s tests -t .`
