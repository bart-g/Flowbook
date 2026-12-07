import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { run } from "../src/cli.js";

const sample = join(fileURLToPath(import.meta.url), "..", "..", "data", "sample.txt");

function capture(argv) {
  let out = "";
  let err = "";
  const code = run(argv, { out: (s) => (out += s), err: (s) => (err += s) });
  return { code, out, err };
}

test("prints word count and top words", () => {
  const { code, out } = capture(["--top", "2", sample]);
  assert.equal(code, 0);
  assert.match(out, /^Words: \d+\n/);
  assert.equal(out.trim().split("\n").length, 3);
  assert.match(out, /\d+ {2}the\n/);
});

test("--top 0 prints only the count", () => {
  const { code, out } = capture(["--top", "0", sample]);
  assert.equal(code, 0);
  assert.equal(out.trim().split("\n").length, 1);
});

test("bad --top exits 2", () => {
  const { code, err } = capture(["--top", "two", sample]);
  assert.equal(code, 2);
  assert.match(err, /--top/);
});

test("missing file exits 2", () => {
  const { code, err } = capture(["no-such-file.txt"]);
  assert.equal(code, 2);
  assert.match(err, /^error:/);
});

test("no file argument prints usage and exits 2", () => {
  const { code, err } = capture([]);
  assert.equal(code, 2);
  assert.match(err, /usage/);
});
