"""T17 review N1: `flowbook.showtext.show`, the one helper for text from agents or the human that
is shown in task.md, the board, `task show` and the brief. The events keep the text unchanged."""

import unicodedata
import unittest

from flowbook.showtext import show


class Show(unittest.TestCase):
    def test_plain_text_is_unchanged(self):
        for text in ("Keep the old column order?", "a — b | c", "tab\there", "Zażółć ✓"):
            self.assertEqual(show(text), text)

    def test_line_breaks_become_spaces(self):
        for brk in ("\n", "\r\n", "\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85",
                    "\u2028", "\u2029"):
            with self.subTest(brk=repr(brk)):
                self.assertEqual(show(f"one{brk}two"), "one two")
        self.assertEqual(show("a\n\n## H\n"), "a  ## H")

    def test_control_characters_are_escaped(self):
        self.assertEqual(show("b c\x07d\x1b[31m"), "b c\\x07d\\x1b[31m")
        self.assertEqual(show("\x00\x08\x7f\x9b"), "\\x00\\x08\\x7f\\x9b")

    def test_direction_controls_are_escaped(self):
        self.assertEqual(show("a\u202eb\u2066c\u200f"), "a\\u202eb\\u2066c\\u200f")

    def test_non_text_values(self):
        self.assertEqual(show(None), "None")
        self.assertEqual(show(3), "3")

    def test_result_is_one_safe_line(self):
        text = "".join(chr(i) for i in range(0, 0x250)) + "\u2028\u202e"
        out = show(text)
        self.assertEqual(len(out.splitlines()), 1)
        for ch in out:
            if ch != "\t":
                self.assertNotEqual(unicodedata.category(ch), "Cc", repr(ch))
            self.assertNotIn(ch, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                                 "\u2066\u2067\u2068\u2069")
