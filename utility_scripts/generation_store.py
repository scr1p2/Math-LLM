"""Short-lived storage for completed generation results.

The stream already delivers content to the browser, but the PDF endpoint should
render the exact validated result the server produced instead of trusting a
client-supplied copy.  A random token is returned in the terminal stream event
and exchanged for the stored result when the user requests a PDF.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RESULT_TTL_SECONDS = 3600
RESULT_DIRECTORY_NAME = "mathllm_generation_results"
MAX_STORED_CONTENT_CHARS = 200_000
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _result_directory() -> Path:
    directory = Path(tempfile.gettempdir()) / RESULT_DIRECTORY_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _cleanup_expired(now: float | None = None) -> None:
    current = time.time() if now is None else now
    try:
        entries = list(_result_directory().glob("*.json"))
    except OSError:
        return
    for entry in entries:
        try:
            if current - entry.stat().st_mtime > RESULT_TTL_SECONDS:
                entry.unlink(missing_ok=True)
        except OSError:
            logger.debug("generation_result.cleanup_failed path=%s", entry)


def stash_generation(
    content: str,
    *,
    kind: str,
    complete: bool,
    finish_reason: str = "stop",
    warnings: list[str] | None = None,
) -> str:
    """Persist one completed generation and return its exchange token."""
    _cleanup_expired()
    token = secrets.token_urlsafe(18)
    payload: dict[str, Any] = {
        "content": content[:MAX_STORED_CONTENT_CHARS],
        "kind": kind,
        "complete": bool(complete),
        "finish_reason": finish_reason,
        "warnings": list(warnings or []),
        "created_at": time.time(),
    }
    path = _result_directory() / f"{token}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    logger.info(
        "generation_result.stash token=%s kind=%s complete=%s chars=%s",
        token,
        kind,
        complete,
        len(content),
    )
    return token


def load_generation(token: str) -> dict[str, Any] | None:
    """Return a stored generation, or ``None`` when invalid/expired."""
    if not _TOKEN_PATTERN.fullmatch(token or ""):
        return None
    _cleanup_expired()
    path = _result_directory() / f"{token}.json"
    try:
        if not path.is_file():
            return None
        if time.time() - path.stat().st_mtime > RESULT_TTL_SECONDS:
            path.unlink(missing_ok=True)
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        logger.warning("generation_result.load_failed token=%s", token)
        return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("content"), str):
        return None
    return payload
