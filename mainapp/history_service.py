"""Persistence helpers for user-owned history entries."""

import json
import logging
import re
from datetime import timedelta
from typing import Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone

from mainapp.models import HistoryEntry

logger = logging.getLogger(__name__)


def _clean_text(value: Any, limit: int = 200) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _payload_size(payload: Any) -> int:
    try:
        return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        return 0


def _title_for(kind: str, payload: dict[str, Any]) -> str:
    inputs = payload.get("inputs") or {}
    if kind == HistoryEntry.Kind.SOLVER:
        source = _clean_text(inputs.get("problem") or inputs.get("transcribed_problem") or "", 180)
        if source:
            return source
        return "Solver solution"
    if kind == HistoryEntry.Kind.GENERATOR:
        concepts = _clean_text(", ".join(inputs.get("concepts") or []), 180)
        if concepts:
            return f"Generated problems: {concepts}"
        return "Generated problem set"
    if kind == HistoryEntry.Kind.GRAPH:
        spec = payload.get("spec") or {}
        expressions = spec.get("expressions") or []
        if expressions:
            first = expressions[0]
            if isinstance(first, dict):
                return _clean_text(first.get("latex") or first.get("expression") or "", 180)
            return _clean_text(str(first), 180)
        return "Saved graph"
    return "Saved session"


def create_entry(
    *,
    user,
    kind: str,
    payload: dict[str, Any],
    checkpoint: dict[str, Any] | None = None,
    status: str = HistoryEntry.Status.IN_PROGRESS,
    title: str | None = None,
) -> HistoryEntry:
    """Create a history entry after basic payload validation."""
    if _payload_size(payload) > 20_000_000:
        raise ValueError("History payload is too large.")
    if _payload_size(checkpoint or {}) > 20_000_000:
        raise ValueError("History checkpoint is too large.")
    now = timezone.now()
    entry = HistoryEntry(
        user=user,
        kind=kind,
        status=status,
        title=_clean_text(title or _title_for(kind, payload), 200),
        payload=payload,
        checkpoint=checkpoint,
        last_saved_at=now,
        completed_at=now if status == HistoryEntry.Status.COMPLETE else None,
    )
    entry.save()
    return entry


def update_entry(
    entry: HistoryEntry,
    *,
    payload: dict[str, Any] | None = None,
    checkpoint: dict[str, Any] | None = None,
    status: str | None = None,
    title: str | None = None,
) -> HistoryEntry:
    """Update an existing entry and the saved timestamp."""
    if payload is not None:
        entry.payload = payload
    if checkpoint is not None:
        entry.checkpoint = checkpoint
    elif checkpoint is None and status == HistoryEntry.Status.COMPLETE:
        entry.checkpoint = None
    if status is not None:
        entry.status = status
    if title is not None:
        entry.title = _clean_text(title, 200) or entry.title
    if status == HistoryEntry.Status.COMPLETE:
        entry.completed_at = entry.completed_at or timezone.now()
    entry.last_saved_at = timezone.now()
    entry.save(
        update_fields=[
            "payload",
            "checkpoint",
            "status",
            "title",
            "last_saved_at",
            "completed_at",
            "updated_at",
        ]
    )
    return entry


def upsert_entry(
    *,
    user,
    entry_id: int | None,
    kind: str,
    payload: dict[str, Any],
    checkpoint: dict[str, Any] | None = None,
    status: str = HistoryEntry.Status.IN_PROGRESS,
    title: str | None = None,
) -> HistoryEntry:
    if entry_id is not None:
        entry = get_entry_for_user(user, entry_id)
        if entry.kind != kind:
            raise ValueError("This history entry belongs to a different tool.")
        return update_entry(
            entry,
            payload=payload,
            checkpoint=checkpoint,
            status=status,
            title=title,
        )
    return create_entry(
        user=user,
        kind=kind,
        payload=payload,
        checkpoint=checkpoint,
        status=status,
        title=title,
    )


def get_entry_for_user(user, pk: int) -> HistoryEntry:
    return HistoryEntry.objects.get(pk=pk, user=user)


def list_entries(
    *,
    user,
    kind: str | None = None,
    status: str | None = None,
    offset: int = 0,
    limit: int = 25,
):
    queryset = HistoryEntry.objects.filter(user=user)
    if kind:
        queryset = queryset.filter(kind=kind)
    if status:
        queryset = queryset.filter(status=status)
    return queryset[offset:offset + limit]


def count_entries(*, user, kind: str | None = None, status: str | None = None) -> int:
    queryset = HistoryEntry.objects.filter(user=user)
    if kind:
        queryset = queryset.filter(kind=kind)
    if status:
        queryset = queryset.filter(status=status)
    return queryset.count()


def delete_entry(entry: HistoryEntry) -> None:
    if entry.pdf:
        try:
            entry.pdf.delete(save=False)
        except Exception:
            logger.warning("Could not delete history PDF for entry %s", entry.pk, exc_info=True)
    entry.delete()


def delete_entries(entries) -> None:
    for entry in entries:
        delete_entry(entry)


def delete_all_entries(user) -> int:
    entries = list(HistoryEntry.objects.filter(user=user))
    delete_entries(entries)
    return len(entries)


def save_pdf(entry: HistoryEntry, data: bytes, filename: str, content_type: str) -> None:
    """Attach or replace the PDF for an entry."""
    if not data:
        raise ValueError("Cannot attach an empty PDF.")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "")[:180] or "history.pdf"
    if not safe_name.lower().endswith(".pdf"):
        safe_name += ".pdf"
    entry.pdf.save(safe_name, ContentFile(data), save=False)
    entry.pdf_filename = safe_name
    entry.pdf_content_type = content_type or "application/pdf"
    entry.pdf_size_bytes = len(data)
    entry.save(
        update_fields=[
            "pdf",
            "pdf_filename",
            "pdf_content_type",
            "pdf_size_bytes",
            "updated_at",
        ]
    )


def purge_expired_history(retention_days: int) -> int:
    """Delete entries older than the retention window, including PDFs."""
    if retention_days < 0:
        retention_days = 0
    cutoff = timezone.now() - timedelta(days=retention_days)
    entries = list(HistoryEntry.objects.filter(created_at__lt=cutoff))
    delete_entries(entries)
    logger.info("Purged %s expired history entries", len(entries))
    return len(entries)


def payload_size(payload: dict[str, Any]) -> int:
    return _payload_size(payload)