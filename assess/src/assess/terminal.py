"""Text from a model, a provider or a report, made safe to print on a terminal.

A model's answer can hold control characters: ESC starts a sequence that moves the
cursor, clears the screen or changes the window title; CR goes back to the start of the
line. Printed as they are, they could hide or fake a finding. Here each such character
is written as a visible escape (\\x1b, \\n, \\u202e), so the operator sees what was sent.
The report keeps the text as the model gave it: JSON escapes it there.
"""

from __future__ import annotations

import unicodedata

# Cc: C0, DEL, C1 (ESC, CR, LF, ...). Cf: format characters, among them the bidi overrides
# that reorder text on screen. Zl, Zp: line and paragraph separators.
_UNSAFE = {"Cc", "Cf", "Zl", "Zp"}
_NAMED = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _escape(ch: str) -> str:
    if ch in _NAMED:
        return _NAMED[ch]
    code = ord(ch)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}"


def safe(value: object) -> str:
    """str(value) with every control, format and line-separator character escaped."""
    text = str(value)
    if text.isprintable():  # the usual case: nothing to do
        return text
    return "".join(_escape(ch) if unicodedata.category(ch) in _UNSAFE else ch for ch in text)
