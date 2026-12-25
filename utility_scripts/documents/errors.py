"""Structured, user-facing document errors.

The HTTP layer maps these codes to responses while the renderer/compiler
adapters raise them.  Keeping the codes separate from Django makes the document
pipeline reusable outside the web app.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DocumentError(Exception):
    """A document preparation or compilation failure."""

    code: str
    message: str
    retryable: bool = True
    status: int = 422

    def __str__(self) -> str:
        return self.message


def classify_document_error(exc: BaseException) -> DocumentError:
    """Normalize known renderer/compiler failures into a stable code."""
    if isinstance(exc, DocumentError):
        return exc
    message = str(exc)
    lowered = message.lower()
    if "timed out" in lowered:
        return DocumentError("PDF_TIMEOUT", message)
    if "not installed" in lowered or "not available on path" in lowered:
        return DocumentError("COMPILER_UNAVAILABLE", message, retryable=False)
    if "no solution content" in lowered or "no latex document body" in lowered:
        return DocumentError("EMPTY_OUTPUT", message)
    if isinstance(exc, ValueError):
        return DocumentError("LATEX_VALIDATION", message)
    return DocumentError("COMPILER_ERROR", message)
