"""Text from agents or the human, made safe to show (T17 review B1, S1, N1).

Events keep text exactly as it was given. Whatever renders such text into `task.md`, the board,
`task show` or the brief passes it through `show` first, so it is always one line that cannot
add lines, headings or terminal codes:

- every line break (`str.splitlines`: \\n, \\r, \\v, \\f, \\x1c-\\x1e, \\x85, U+2028, U+2029)
  becomes one space;
- every other control character (C0 except tab, DEL, C1) is written as `\\xNN`;
- the direction controls (U+200E, U+200F, U+202A-U+202E, U+2066-U+2069) are written as `\\uNNNN`.
"""

_DIRECTION = frozenset([0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])


def _escape(ch):
    o = ord(ch)
    if ch == "\t":
        return ch
    if o < 0x20 or 0x7F <= o <= 0x9F:
        return f"\\x{o:02x}"
    if o in _DIRECTION:
        return f"\\u{o:04x}"
    return ch


def show(text):
    """`text` as one line with control characters escaped. Not for text that must keep its form
    (file contents); for field values only."""
    return "".join(_escape(ch) for ch in " ".join(str(text).splitlines()))
