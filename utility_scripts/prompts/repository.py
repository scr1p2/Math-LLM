"""Prompt file repository with file-change invalidation.

Prompt files are user-editable content, so a process-lifetime cache is too
sticky during development.  This repository caches by path, mtime, and size.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

PROMPT_DIRECTORY = Path(__file__).resolve().parent.parent.parent / "prompts"
END_MARKER = "%% MATHLLM-END"
_END_MARKER_PATTERN = re.compile(
    r"(?im)^[ \t]*%+[ \t]*MATHLLM[-_ ]*END\b[^\n]*$"
)
_INTERNAL_MARKER_PATTERN = re.compile(
    r"(?im)^[ \t]*%+[ \t]*MATHLLM\b[^\n]*$"
)
_PROMPT_CACHE: dict[str, tuple[int, int, str]] = {}


def prompt_path(name: str) -> Path:
    """Resolve a prompt name to a file under the project prompts directory."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name or ""):
        raise ValueError(f"Invalid prompt name: {name!r}")
    path = PROMPT_DIRECTORY / f"{name}.txt"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path


def load_prompt(name: str) -> str:
    """Return prompt text, refreshing the cache when the file changes."""
    path = prompt_path(name)
    stat = path.stat()
    key = str(path)
    cached = _PROMPT_CACHE.get(key)
    signature = (stat.st_mtime_ns, stat.st_size)
    if cached and cached[:2] == signature:
        return cached[2]

    text = path.read_text(encoding="utf-8")
    _PROMPT_CACHE[key] = (signature[0], signature[1], text)
    logger.debug("prompt.loaded name=%s path=%s size=%s", name, path, len(text))
    return text


def ensure_placeholders(text: str, placeholders: tuple[str, ...]) -> None:
    """Raise when a prompt no longer contains required placeholders."""
    missing = [token for token in placeholders if token not in text]
    if missing:
        raise ValueError(
            "Prompt is missing required placeholder(s): " + ", ".join(missing)
        )


def append_completion_marker(text: str) -> str:
    """Append the mandatory completion marker to a model prompt.

    The marker is the final line the model must produce.  A missing marker is
    one signal that the stream stopped early, even when the transport reports a
    clean end of response.
    """
    instruction = (
        "After the entire response is finished, output this exact final line "
        "and nothing after it:"
    )
    return text.rstrip() + "\n\n" + instruction + "\n" + END_MARKER + "\n"


def strip_internal_markers(text: str) -> str:
    """Remove any internal ``%% MATHLLM-*`` marker lines from model output."""
    cleaned = _INTERNAL_MARKER_PATTERN.sub("", text or "")
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def strip_completion_marker(text: str) -> tuple[str, bool]:
    """Remove the completion marker and report whether it was present."""
    found = bool(_END_MARKER_PATTERN.search(text or ""))
    return strip_internal_markers(text), found
