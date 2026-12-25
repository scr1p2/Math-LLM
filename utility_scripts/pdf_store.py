"""Short-lived storage for named PDF previews.

The compiled PDF is already returned from the POST endpoint.  The embedded
browser viewer, however, saves a ``blob:`` URL under its random UUID.  Serving
the preview from a same-origin URL that ends in the planned filename lets the
viewer's own download action use that name too.

Previews live in the system temporary directory and expire quickly.  The token
is unguessable and never used as a filesystem path without validation.
"""

from __future__ import annotations

import logging
import re
import secrets
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

PREVIEW_TTL_SECONDS = 3600
PREVIEW_DIRECTORY_NAME = "mathllm_pdf_preview"

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$")


def _preview_directory() -> Path:
    directory = Path(tempfile.gettempdir()) / PREVIEW_DIRECTORY_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _cleanup_expired(now: float | None = None) -> None:
    current = time.time() if now is None else now
    try:
        entries = list(_preview_directory().glob("*.pdf"))
    except OSError:
        return
    for entry in entries:
        try:
            if current - entry.stat().st_mtime > PREVIEW_TTL_SECONDS:
                entry.unlink(missing_ok=True)
        except OSError:
            logger.debug("pdf_preview.cleanup_failed path=%s", entry)


def stash_pdf(pdf_bytes: bytes, filename: str) -> str:
    """Persist PDF bytes under a fresh token and return that token."""
    _cleanup_expired()
    token = secrets.token_urlsafe(18)
    path = _preview_directory() / f"{token}.pdf"
    path.write_bytes(pdf_bytes)
    logger.info(
        "pdf_preview.stash token=%s filename=%s size_bytes=%s",
        token,
        filename,
        len(pdf_bytes),
    )
    return token


def load_pdf(token: str, filename: str) -> Path | None:
    """Return the stored preview path, or ``None`` when it is invalid/expired."""
    if not _TOKEN_PATTERN.fullmatch(token or ""):
        return None
    if not _FILENAME_PATTERN.fullmatch(filename or "") or ".." in filename:
        return None

    _cleanup_expired()
    path = _preview_directory() / f"{token}.pdf"
    try:
        if not path.is_file():
            return None
        if time.time() - path.stat().st_mtime > PREVIEW_TTL_SECONDS:
            path.unlink(missing_ok=True)
            return None
    except OSError:
        return None
    return path
