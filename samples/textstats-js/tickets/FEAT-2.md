# FEAT-2: Reading time

| Field | Value |
|---|---|
| Type | feature |
| Status | open |
| Requested by | editor team |

## Why
Editors want to show an estimated reading time next to each article.

## What
Add a function `readingTime(text, wordsPerMinute = 200)` to `src/textstats.js`, and a
`--reading-time` flag to the command line.

## Acceptance criteria
1. `readingTime` returns whole minutes, rounded up: `Math.ceil(countWords(text) / wordsPerMinute)`.
   Examples at 200 words per minute: 1 word gives 1; 200 words give 1; 201 words give 2.
2. Empty or blank text gives 0.
3. `wordsPerMinute` that is not a positive number (0, a negative number, `NaN`) throws a
   `RangeError`.
4. With `--reading-time`, the command line prints one more line after the top words:
   `Reading time: N min`. Without the flag the output does not change.
5. New tests cover criteria 1 to 4. Build and tests pass: `node scripts/build.js && node --test`
6. No npm packages. Node standard library only.
