"""Remove control characters from text that comes from a cluster or an LLM server."""

from __future__ import annotations

import re

# C0 controls except tab (0x09) and newline (0x0a), DEL, C1 controls (0x80 to 0x9f) and the Unicode line and
# paragraph separators. ESC (0x1b) is removed, so colour codes and OSC title sequences cannot act on a terminal.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
# Bidirectional marks and overrides (U+061C, U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069) and zero-width characters
# (U+200B to U+200D, U+2060, U+FEFF) change how a log line reads without changing what it contains.
# Also removed: the soft hyphen, the combining grapheme joiner, Hangul and Mongolian fillers, variation selectors and the
# tag characters U+E0000 to U+E007F, which can carry hidden text to a reader or to a model that reads the log.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u180e\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\u3164\ufe00-\ufe0f\ufeff\uffa0"
    "\U000e0000-\U000e007f]"
)
# A line that starts with a GitHub Actions workflow command (`::error::`, `::add-mask::`, `##[group]`) is read by the runner
# as a command. A space is put inside the marker so cluster text on its own line cannot act as one.
_COMMAND = re.compile(r"^([ \t]*)(::(?=[A-Za-z-]+[ :])|##(?=\[))", re.M)
# A complete escape sequence is removed together with its payload, so the text does not keep "[31m" or a title.
_SEQUENCE = re.compile(
    "(?:\x1b\\][^\x07\x1b]*(?:\x07|\x1b\\\\|$))"  # OSC, ended by BEL or ST
    "|(?:\x1b\\[[0-?]*[ -/]*[@-~])"  # CSI
)


def clean(text: object) -> str:
    """Return text without terminal control characters. Tab and newline stay."""
    text = _INVISIBLE.sub("", _CONTROL.sub("", _SEQUENCE.sub("", str(text))))
    return _COMMAND.sub(lambda m: m.group(1) + m.group(2)[0] + " " + m.group(2)[1:], text)
