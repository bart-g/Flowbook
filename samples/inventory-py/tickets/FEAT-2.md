# FEAT-2: JSON output for the report command

| Field | Value |
|---|---|
| Type | feature |
| Status | open |
| Requested by | purchasing team |

## Why
Purchasing wants to load the report into another program. The text report is hard to parse.

## What
Add a `--format` option to `python3 -m inventory report`. Values: `text` (default) and `json`.

## Acceptance criteria
1. `python3 -m inventory report data/sample.csv` prints the same text as today (no change to the
   default output).
2. `python3 -m inventory report --format json data/sample.csv` prints one JSON object and exits 0.
3. The object has exactly these keys:
   - `items`: number of items (integer).
   - `total_value`: total stock value as a string with two decimals, for example `"47.50"`.
   - `reorder`: a list, one entry per item to reorder, in file order. Each entry has
     `sku` (string), `name` (string), `quantity` (integer) and `reorder_level` (integer).
4. Money is never written as a JSON number (to avoid float rounding).
5. `--format xml` (or any other value) exits with code 2 and an error message from the argument
   parser.
6. New tests cover criteria 2 to 5. All tests pass: `python3 -m unittest discover -s tests -t .`
7. No new third-party packages. Standard library only.
