// Shows textstats-js BUG-1. Fails on the seeded code, passes after the fix.
import { test } from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const src = process.env.TEXTSTATS_SRC
  ? pathToFileURL(process.env.TEXTSTATS_SRC).href
  : new URL("../../textstats-js/src/textstats.js", import.meta.url).href;
const { countWords } = await import(src);

test("line break separates words", () => {
  assert.equal(countWords("one\ntwo"), 2);
});

test("tab separates words", () => {
  assert.equal(countWords("one\ttwo"), 2);
});

test("two spaces in a row count as one separator", () => {
  assert.equal(countWords("one  two"), 2);
});
