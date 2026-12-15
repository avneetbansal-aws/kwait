"""Remove control characters from text that comes from a cluster or an LLM server."""

from __future__ import annotations

import re

# C0 controls except tab (0x09) and newline (0x0a), DEL, C1 controls (0x80 to 0x9f) and the Unicode line and
# paragraph separators. ESC (0x1b) is removed, so colour codes and OSC title sequences cannot act on a terminal.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
# Bidirectional marks and overrides (U+061C, U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069) and zero-width characters
# (U+200B to U+200D, U+2060, U+FEFF) change how a log line reads without changing what it contains.
_INVISIBLE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
# A complete escape sequence is removed together with its payload, so the text does not keep "[31m" or a title.
_SEQUENCE = re.compile(
    "(?:\x1b\\][^\x07\x1b]*(?:\x07|\x1b\\\\|$))"  # OSC, ended by BEL or ST
    "|(?:\x1b\\[[0-?]*[ -/]*[@-~])"  # CSI
)


def clean(text: object) -> str:
    """Return text without terminal control characters. Tab and newline stay."""
    return _INVISIBLE.sub("", _CONTROL.sub("", _SEQUENCE.sub("", str(text))))
