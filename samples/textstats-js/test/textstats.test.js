import { test } from "node:test";
import assert from "node:assert/strict";
import { countWords, normalise, topWords, words } from "../src/textstats.js";

test("countWords counts words separated by single spaces", () => {
  assert.equal(countWords("the quick brown fox"), 4);
});

test("countWords ignores leading and trailing spaces", () => {
  assert.equal(countWords("  hello world  "), 2);
});

test("countWords of empty or blank text is 0", () => {
  assert.equal(countWords(""), 0);
  assert.equal(countWords("   "), 0);
});

test("words keeps punctuation on the word", () => {
  assert.deepEqual(words("Hi, there."), ["Hi,", "there."]);
});

test("normalise lower-cases and strips end punctuation", () => {
  assert.equal(normalise("\"Hello!\""), "hello");
  assert.equal(normalise("don't"), "don't");
  assert.equal(normalise("--"), "");
});

test("topWords orders by count, then alphabetically", () => {
  assert.deepEqual(topWords("b a b c a b", 2), [
    { word: "b", count: 3 },
    { word: "a", count: 2 },
  ]);
  assert.deepEqual(topWords("z y x", 2), [
    { word: "x", count: 1 },
    { word: "y", count: 1 },
  ]);
});

test("topWords merges case and punctuation", () => {
  assert.deepEqual(topWords("Cat cat. CAT!", 1), [{ word: "cat", count: 3 }]);
});

test("topWords with n = 0 is empty", () => {
  assert.deepEqual(topWords("a b c", 0), []);
});
