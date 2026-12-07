#!/usr/bin/env node
// Command line: textstats [--top N] <file>
import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { pathToFileURL } from "node:url";
import { countWords, topWords } from "./textstats.js";

/**
 * Run the command line. Returns the exit code; writes to the given streams.
 * @param {string[]} argv
 * @param {{out: (s: string) => void, err: (s: string) => void}} io
 */
export function run(argv, io) {
  let parsed;
  try {
    parsed = parseArgs({
      args: argv,
      options: { top: { type: "string", default: "5" } },
      allowPositionals: true,
    });
  } catch (error) {
    io.err(`error: ${error.message}\n`);
    return 2;
  }
  const { values, positionals } = parsed;
  if (positionals.length !== 1) {
    io.err("usage: textstats [--top N] <file>\n");
    return 2;
  }
  const top = Number(values.top);
  if (!Number.isInteger(top) || top < 0) {
    io.err("error: --top must be a whole number, 0 or more\n");
    return 2;
  }
  let text;
  try {
    text = readFileSync(positionals[0], "utf8");
  } catch (error) {
    io.err(`error: ${error.message}\n`);
    return 2;
  }
  io.out(`Words: ${countWords(text)}\n`);
  for (const { word, count } of topWords(text, top)) {
    io.out(`${String(count).padStart(4)}  ${word}\n`);
  }
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  process.exitCode = run(process.argv.slice(2), {
    out: (s) => process.stdout.write(s),
    err: (s) => process.stderr.write(s),
  });
}
