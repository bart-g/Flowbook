# textstats

Word counts and the most frequent words for a plain-text file. Node 20 or later, standard
library only: no npm packages, no network needed.

## Use
```
node src/cli.js --top 3 data/sample.txt
```

## Build and test
Run from this folder:
```
node scripts/build.js    # build: syntax-check every .js file
node --test              # tests
```
`npm run build` and `npm test` run the same commands.

## Layout
- `src/textstats.js`: word splitting, counting, top words.
- `src/cli.js`: the command line.
- `scripts/build.js`: the build step.
- `test/`: tests.
- `data/sample.txt`: example input.
- `tickets/`: open tickets, as Markdown.
