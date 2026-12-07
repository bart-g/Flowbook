# BUG-1: Word count is wrong for text with line breaks or double spaces

| Field | Value |
|---|---|
| Type | bug |
| Status | open |
| Reported by | editor team |

## What happens
`textstats data/sample.txt` prints `Words: 13`. The file has 14 words.
Words on either side of a line break are counted as one word. Two spaces in a row also give a
wrong count. The top-words list is wrong for the same reason: `the` shows 4, but the file has
5 of them.

## What should happen
The docs for `countWords` say: "Any whitespace (spaces, tabs, line breaks) separates words."

## Steps to reproduce
```
node src/cli.js data/sample.txt
```
Expected: `Words: 14`, and `5  the` at the top of the list.
Actual: `Words: 13`, and `4  the`.

## Done when
- Spaces, tabs, line breaks and runs of them all separate words.
- Tests cover a line break, a tab and two spaces in a row.
- Build and tests pass: `node scripts/build.js && node --test`
