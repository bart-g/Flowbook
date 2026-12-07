# Answer key: textstats-js BUG-1

Not part of the sample. Keep it away from the worker.

- Defect: `src/textstats.js`, function `words`, the call `trimmed.split(" ")`. It splits only on
  a single space. A line break, a tab, or a second space stays inside a "word" or makes an empty
  one.
- Fix: `trimmed.split(/\s+/)`.
- Why the suite passes today: the tests use single spaces only, and the CLI test matches
  `Words: \d+` rather than a number.
- Repro test: `bug-repro.test.js` in this folder. It fails on the seeded code and passes after the
  fix. Run from the repo root: `node --test samples/keys/textstats-js/bug-repro.test.js`
  (it imports the sample by relative path `../../textstats-js/src/textstats.js`; if the sample
  is copied elsewhere, set `TEXTSTATS_SRC` to the path of `src/textstats.js`).
