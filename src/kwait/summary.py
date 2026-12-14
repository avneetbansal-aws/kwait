"""A short Markdown summary for the GitHub Actions job summary page (the file named by GITHUB_STEP_SUMMARY)."""

from __future__ import annotations

import os
from typing import Optional

from .llm import _redact
from .sanitize import clean

SHOWN = 3


def _code(text: str) -> str:
    """Inline code, so that cluster text cannot become Markdown, HTML or an @mention on the summary page."""
    flat = " ".join(clean(text).replace("`", "'").split())
    return f"`{flat}`"


def render(result, api_key: str = "") -> str:
    label = f"{result.kind.lower()}/{result.name}" if result.name else "resource"
    if result.outcome == "ready":
        lines = [f"### kwait: {_code(label)} is ready", "", f"Ready after {int(result.elapsed)}s."]
    elif result.outcome == "error":
        lines = [f"### kwait: error for {_code(label)}", "", f"Error: {_code(result.summary)}"]
    else:
        headline = "failed" if result.outcome == "failed" else f"timed out after {int(result.elapsed)}s"
        lines = [f"### kwait: {_code(label)} {headline}", "", f"Outcome: {result.outcome}. {_code(result.summary)}"]
    for i, cause in enumerate(result.causes[:SHOWN]):
        lines += ["", f"**{'Cause' if i == 0 else 'Also possible'}:** {_code(cause.title)}", ""]
        lines.append(f"Evidence: {_code(cause.evidence)}")
    if result.outcome in ("failed", "timeout") and not result.causes:
        lines += ["", "No known cause found."]
    return _redact("\n".join(lines) + "\n\n", api_key)


def append(result, api_key: str = "", path: Optional[str] = None) -> None:
    """Append the summary when GITHUB_STEP_SUMMARY is set. A write problem never changes the exit code."""
    path = path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(render(result, api_key))
    except OSError:
        pass
