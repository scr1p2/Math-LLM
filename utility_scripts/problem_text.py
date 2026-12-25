"""Normalize problem text received from users or the vision transcription."""

from __future__ import annotations

import re

_FENCE_LINE = re.compile(
    r"(?m)^[ \t]*(?:`{3,}|~{3,})[ \t]*(?:[A-Za-z0-9_+.-]+)?[ \t]*\r?$"
)
_FENCE_TOKEN = re.compile(
    r"(?:`{3,}|~{3,})[ \t]*(?:[A-Za-z0-9_+.-]+)?"
)
_EXTRA_BLANK_LINES = re.compile(r"\n{3,}")


def strip_code_fences(text: str) -> str:
    """Remove Markdown code-fence delimiters while preserving their content.

    Vision models sometimes wrap a transcription in a fenced block such as
    a ``latex`` code block. Fences are transport formatting rather than part of
    the math problem, so remove the delimiter lines and any inline fence
    tokens, then trim and collapse accidental blank lines.  Inline single
    backticks and the problem content itself are left untouched.
    """
    if not text:
        return ""
    cleaned = _FENCE_LINE.sub("", text)
    cleaned = _FENCE_TOKEN.sub("", cleaned)
    cleaned = _EXTRA_BLANK_LINES.sub("\n\n", cleaned)
    return cleaned.strip()
