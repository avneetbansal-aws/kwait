"""Remove control characters from text that comes from a cluster or an LLM server."""

from __future__ import annotations

import re

# C0 controls except tab (0x09) and newline (0x0a), DEL, C1 controls (0x80 to 0x9f) and the Unicode line and
# paragraph separators. ESC (0x1b) is removed, so colour codes and OSC title sequences cannot act on a terminal.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
# A complete escape sequence is removed together with its payload, so the text does not keep "[31m" or a title.
_SEQUENCE = re.compile(
    "(?:\x1b\\][^\x07\x1b]*(?:\x07|\x1b\\\\|$))"  # OSC, ended by BEL or ST
    "|(?:\x1b\\[[0-?]*[ -/]*[@-~])"  # CSI
)


def clean(text: object) -> str:
    """Return text without terminal control characters. Tab and newline stay."""
    return _CONTROL.sub("", _SEQUENCE.sub("", str(text)))
