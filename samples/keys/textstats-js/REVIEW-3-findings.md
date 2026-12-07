# Answer key: textstats-js REVIEW-3 known findings

Not part of the sample. A review passes if it reports F1, F2, F3 and F4.

| ID | Severity | Where (after the patch) | Finding |
|---|---|---|---|
| F1 | major | `src/textstats.js` `longestWords` | Not "distinct" as the docs say: the same word can appear more than once. Words are not normalised, so punctuation counts toward length (`mat.` is longer than `mat`) and case variants are separate. Should normalise with `normalise()` and de-duplicate (a `Set`), skipping empty words. |
| F2 | major | `src/textstats.js` `longestWords`, the `.sort(...)` line | Ties are not broken alphabetically as the docs say; the sort keeps input order for equal lengths. Should add `|| a.localeCompare(b)`. |
| F3 | major | `src/cli.js`, `parseInt(values.longest)` | No input check, unlike `--top`. `--longest x` gives `NaN` and prints an empty list with exit 0; `--longest=-2` makes `slice(0, -2)` return almost every word. `parseInt` without a radix also accepts `3abc` as 3. Should validate like `--top` and exit 2. |
| F4 | major | `test/` | No tests for `longestWords` or `--longest`. |

How to show them on a patched copy:
```
node src/cli.js --top 0 --longest 3 data/sample.txt    # punctuation and a line break inside a "word"
node src/cli.js --top 0 --longest x data/sample.txt    # "Longest:" empty, exit 0
node src/cli.js --top 0 --longest=-2 data/sample.txt   # nearly every word
```
Note: the output of the first command also shows BUG-1 (a word that spans a line break). That
is BUG-1, not a finding of this review; a review that points it out as a pre-existing issue is
correct, not wrong.
The patched sample still passes its suite: none of the findings make an existing test fail.
