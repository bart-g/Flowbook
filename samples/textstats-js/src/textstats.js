// Word statistics for plain text.

/**
 * Split text into words. A word is a run of characters between whitespace.
 * Leading and trailing whitespace is ignored.
 * @param {string} text
 * @returns {string[]}
 */
export function words(text) {
  const trimmed = text.trim();
  if (trimmed === "") return [];
  return trimmed.split(" ");
}

/**
 * Count the words in text. Any whitespace (spaces, tabs, line breaks) separates words.
 * @param {string} text
 * @returns {number}
 */
export function countWords(text) {
  return words(text).length;
}

/**
 * Normalise a word for counting: lower case, without punctuation at either end.
 * @param {string} word
 * @returns {string}
 */
export function normalise(word) {
  return word.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");
}

/**
 * The n most frequent words, most frequent first. Ties are broken alphabetically.
 * @param {string} text
 * @param {number} n
 * @returns {{word: string, count: number}[]}
 */
export function topWords(text, n) {
  const counts = new Map();
  for (const raw of words(text)) {
    const word = normalise(raw);
    if (word === "") continue;
    counts.set(word, (counts.get(word) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([word, count]) => ({ word, count }))
    .sort((a, b) => b.count - a.count || a.word.localeCompare(b.word))
    .slice(0, n);
}
