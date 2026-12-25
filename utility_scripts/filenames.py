"""Metadata-driven, safe PDF and LaTeX filenames for MathLLM exports.

The solver and generator both export documents. Their filenames should say
which feature produced the file and which selections shaped it, while staying
portable across Windows, macOS, and Linux. This module is the single source of
truth for those names and for the ``Content-Disposition`` header.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from django.utils import timezone

MAX_FILENAME_LENGTH = 120
MAX_PART_LENGTH = 48

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{number}" for number in range(1, 10)),
        *(f"lpt{number}" for number in range(1, 10)),
    }
)


@dataclass(frozen=True)
class DocumentMetadata:
    """The user selections and workflow details behind one exported document."""

    kind: str  # "solver" or "generator"
    source: str | None = None  # solver: "text"/"typed" or "image"
    branch: str | None = None
    techniques: tuple[str, ...] = ()
    concepts: tuple[str, ...] = ()
    style: str | None = None
    difficulty: str | None = None
    count: int | None = None
    include_solutions: bool | None = None
    custom_name: str | None = None
    created_at: datetime | None = None


def slugify(value: str) -> str:
    """Return a lowercase ASCII slug suitable for portable filenames."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.replace("&", " and ")
    text = re.sub(r"['\u2019]", "", text)
    text = re.sub(r"[^A-Za-z0-9]+", "-", text)
    return text.strip("-").lower()


def _bounded_slug(value: str) -> str:
    slug = slugify(value)
    if len(slug) <= MAX_PART_LENGTH:
        return slug
    truncated = slug[: MAX_PART_LENGTH - 9].rstrip("-")
    digest = hashlib.sha1(slug.encode("utf-8")).hexdigest()[:8]
    return f"{truncated}-{digest}"


def _timestamp(created_at: datetime | None) -> str:
    value = created_at or timezone.now()
    if timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return timezone.localtime(value).strftime("%Y%m%d-%H%M%S")


def _solver_parts(meta: DocumentMetadata) -> list[str]:
    parts: list[str] = []
    if meta.branch:
        parts.append(_bounded_slug(meta.branch))
    techniques = [_bounded_slug(name) for name in meta.techniques if name]
    techniques = [name for name in techniques if name]
    if techniques:
        parts.extend(techniques[:2])
        if len(techniques) > 2:
            parts.append(f"{len(techniques) - 2}-more")
    source = (meta.source or "").strip().lower()
    if source in {"text", "typed"}:
        parts.append("typed")
    elif source == "image":
        parts.append("image")
    return parts


def _generator_parts(meta: DocumentMetadata) -> list[str]:
    parts: list[str] = []
    concepts = [_bounded_slug(name) for name in meta.concepts if name]
    concepts = [name for name in concepts if name]
    if concepts:
        parts.append(concepts[0])
        if len(concepts) > 1:
            parts.append(f"{len(concepts)}-concepts")
    if meta.style:
        parts.append(_bounded_slug(meta.style))
    if meta.difficulty:
        parts.append(_bounded_slug(meta.difficulty))
    if meta.count:
        parts.append(f"{meta.count}-problems")
    if meta.include_solutions is not None:
        parts.append("solutions" if meta.include_solutions else "hints")
    return parts


def _descriptor_parts(meta: DocumentMetadata) -> list[str]:
    if meta.custom_name and meta.custom_name.strip():
        return [_bounded_slug(meta.custom_name)]
    if meta.kind == "solver":
        return _solver_parts(meta)
    if meta.kind == "generator":
        return _generator_parts(meta)
    return []


def _join_with_limit(prefix: str, parts: list[str], suffix: str) -> str:
    """Join name parts, truncating safely while keeping the timestamp suffix."""
    parts = [part for part in parts if part]
    available = MAX_FILENAME_LENGTH - len(prefix) - len(suffix)
    if available <= 0:
        parts = []
    else:
        joined = "-".join(parts)
        if len(joined) > available:
            trimmed = joined[: available - 9].rstrip("-")
            digest = hashlib.sha1(joined.encode("utf-8")).hexdigest()[:8]
            parts = [f"{trimmed}-{digest}" if trimmed else digest]
    base = prefix
    if parts:
        base = f"{prefix}-{'-'.join(parts)}"
    return f"{base}{suffix}"


def build_document_filename(
    meta: DocumentMetadata,
    *,
    extension: str = "pdf",
) -> str:
    """Build a descriptive, collision-resistant filename for one export."""
    kind = slugify(meta.kind) or "document"
    prefix = f"mathllm-{kind}"
    parts = _descriptor_parts(meta)
    suffix = f"-{_timestamp(meta.created_at)}.{extension.lstrip('.')}"
    filename = _join_with_limit(prefix, parts, suffix)

    # The mathllm prefix already prevents the Windows device-name collision,
    # but sanitize defensively if a future caller builds names differently.
    stem = filename.rsplit(".", 1)[0]
    if stem.lower() in _WINDOWS_RESERVED_NAMES:
        filename = f"{prefix}-{stem}{suffix}"
    return filename


def sanitize_download_filename(filename: str, *, fallback: str = "mathllm-document.pdf") -> str:
    """Remove path and header-injection characters from a download name."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", filename or "")
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = re.sub(r'[<>:"|?*]', "", name)
    name = name.replace('"', "").replace(":", "-")
    name = re.sub(r"\s+", "-", name)
    name = re.sub(r"-+", "-", name).strip(".-")
    return name or fallback


def with_extension(filename: str, extension: str) -> str:
    """Return the filename with a new final extension."""
    stem = sanitize_download_filename(filename).rsplit(".", 1)[0]
    return f"{stem}.{extension.lstrip('.')}"


def content_disposition(filename: str, disposition: str = "inline") -> str:
    """Build a safe Content-Disposition value with an RFC 5987 UTF-8 name."""
    safe_name = sanitize_download_filename(filename)
    encoded = quote(safe_name, safe="")
    return (
        f'{disposition}; filename="{safe_name}"; '
        f"filename*=UTF-8''{encoded}"
    )
