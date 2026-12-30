"""History list, detail, deletion, and PDF views."""

import math
from datetime import datetime
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from mainapp.graph_math import evaluate_python
from mainapp.history_service import (
    count_entries,
    delete_all_entries,
    delete_entry,
    get_entry_for_user,
    list_entries,
    save_pdf,
)
from mainapp.models import HistoryEntry


GRAPH_PREVIEW_WIDTH = 640
GRAPH_PREVIEW_HEIGHT = 360
GRAPH_PREVIEW_SAMPLES = 180
GRAPH_PREVIEW_SERIES = 6


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _entry_progress(entry: HistoryEntry) -> str:
    payload = entry.payload or {}
    if entry.status in {HistoryEntry.Status.COMPLETE, HistoryEntry.Status.FAILED}:
        return ""
    if entry.kind == HistoryEntry.Kind.GRAPH:
        return "Saved graph"
    if entry.kind == HistoryEntry.Kind.GENERATOR:
        inputs = payload.get("inputs") or {}
        parts = payload.get("completed_parts") or []
        next_batch = payload.get("next_batch")
        if not isinstance(next_batch, int):
            next_batch = len(parts) if isinstance(parts, list) else 0
        next_batch = max(0, next_batch)
        batch_size = payload.get("batch_size")
        count = inputs.get("count")
        if isinstance(batch_size, int) and batch_size > 0 and isinstance(count, int) and count > 0:
            total_batches = math.ceil(count / batch_size)
            saved_batches = min(next_batch, total_batches)
            if saved_batches:
                noun = "batch" if total_batches == 1 else "batches"
                return f"{saved_batches} of {total_batches} {noun} saved"
        if next_batch > 0:
            noun = "batch" if next_batch == 1 else "batches"
            return f"{next_batch} {noun} saved"
        return "No batches saved yet"
    content = payload.get("content") or ""
    if isinstance(content, str) and content.strip():
        return "Partial solution saved"
    return "Progress saved"


def _entry_kind_label(entry: HistoryEntry) -> str:
    return entry.get_kind_display()


def _format_number(value, digits: int = 4) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number):
        return ""
    rounded = round(number, digits)
    if float(rounded).is_integer():
        return str(int(rounded))
    return f"{rounded:.{digits}f}".rstrip("0").rstrip(".")


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _graph_preview(entry: HistoryEntry) -> dict | None:
    """Build a small, safe SVG preview and summary for a saved graph spec."""
    spec = (entry.payload or {}).get("spec")
    if not isinstance(spec, dict):
        return None
    expressions = spec.get("expressions")
    if not isinstance(expressions, list) or not expressions:
        return None
    x_min = _finite_number(spec.get("xMin"))
    x_max = _finite_number(spec.get("xMax"))
    y_min = _finite_number(spec.get("yMin"))
    y_max = _finite_number(spec.get("yMax"))
    if None in (x_min, x_max, y_min, y_max):
        return None
    if x_max <= x_min or y_max <= y_min:
        return None

    width = GRAPH_PREVIEW_WIDTH
    height = GRAPH_PREVIEW_HEIGHT
    parameter = spec.get("parameter") if isinstance(spec.get("parameter"), dict) else {}
    param_name = str(parameter.get("name") or "a")
    param_value = _finite_number(parameter.get("value"))
    if param_value is None:
        param_value = 0.0
    param_min = _finite_number(parameter.get("min"))
    param_max = _finite_number(parameter.get("max"))
    y_margin = (y_max - y_min) * 1.5

    labels = []
    paths = []
    for index, item in enumerate(expressions[:20]):
        if not isinstance(item, dict):
            continue
        raw = str(item.get("expression") or item.get("latex") or "").strip()
        latex = str(item.get("latex") or raw).strip()
        if "=" in raw:
            raw = raw.split("=", 1)[1].strip()
        if not raw:
            continue
        color_class = f"series-{index % GRAPH_PREVIEW_SERIES}"
        labels.append({"latex": latex or raw, "color_class": color_class})
        commands = []
        started = False
        for step in range(GRAPH_PREVIEW_SAMPLES + 1):
            x = x_min + ((x_max - x_min) * step) / GRAPH_PREVIEW_SAMPLES
            variables = {"x": x}
            variables[param_name] = param_value
            try:
                y = evaluate_python(raw, variables)
            except Exception:
                y = math.nan
            if not isinstance(y, (int, float)) or not math.isfinite(y):
                started = False
                continue
            if y < y_min - y_margin or y > y_max + y_margin:
                started = False
                continue
            sx = ((x - x_min) / (x_max - x_min)) * width
            sy = height - ((y - y_min) / (y_max - y_min)) * height
            commands.append(f"{'L' if started else 'M'} {sx:.2f} {sy:.2f}")
            started = True
        if commands:
            paths.append({"d": " ".join(commands), "latex": latex, "color_class": color_class})

    zero_x = ""
    if x_min <= 0 <= x_max:
        zero_x = f"{((0 - x_min) / (x_max - x_min)) * width:.2f}"
    zero_y = ""
    if y_min <= 0 <= y_max:
        zero_y = f"{height - ((0 - y_min) / (y_max - y_min)) * height:.2f}"

    parameter_summary = _format_number(param_value)
    if param_min is not None and param_max is not None:
        parameter_summary = (
            f"{parameter_summary} "
            f"(range {_format_number(param_min)} to {_format_number(param_max)})"
        )

    return {
        "width": width,
        "height": height,
        "paths": paths,
        "labels": labels,
        "grid_x": [f"{(width * step) / 4:.2f}" for step in range(1, 4)],
        "grid_y": [f"{(height * step) / 4:.2f}" for step in range(1, 4)],
        "zero_x": zero_x,
        "zero_y": zero_y,
        "parameter_name": param_name,
        "parameter_summary": parameter_summary,
        "x_range": f"{_format_number(x_min)} to {_format_number(x_max)}",
        "y_range": f"{_format_number(y_min)} to {_format_number(y_max)}",
    }


def _entry_title(entry: HistoryEntry) -> str:
    return entry.title


@login_required
def history_list(request):
    kind = request.GET.get("kind") or ""
    if kind not in {choice[0] for choice in HistoryEntry.Kind.choices}:
        kind = ""
    status = request.GET.get("status") or ""
    if status not in {choice[0] for choice in HistoryEntry.Status.choices}:
        status = ""

    page_size = getattr(settings, "HISTORY_PAGE_SIZE", 25)
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    total = count_entries(user=request.user, kind=kind or None, status=status or None)
    has_any_entries = total > 0 or count_entries(user=request.user) > 0
    total_pages = max(1, math.ceil(total / page_size))
    page = min(page, total_pages)
    offset = (page - 1) * page_size
    entries = list_entries(
        user=request.user,
        kind=kind or None,
        status=status or None,
        offset=offset,
        limit=page_size,
    )

    return render(
        request,
        "mainapp/history.html",
        {
            "entries": entries,
            "items": list(
                zip(
                    entries,
                    [_entry_progress(entry) for entry in entries],
                    [entry.get_kind_display() for entry in entries],
                    [_entry_title(entry) for entry in entries],
                )
            ),
            "kind": kind,
            "status": status,
            "page": page,
            "total_pages": total_pages,
            "total": total,
            "has_any_entries": has_any_entries,
            "page_size": page_size,
            "kind_choices": HistoryEntry.Kind.choices,
            "status_choices": HistoryEntry.Status.choices,
        },
    )


@login_required
def history_detail(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    payload = entry.payload or {}
    content = payload.get("content") or payload.get("problems") or ""
    spec = payload.get("spec")
    return render(
        request,
        "mainapp/history_detail.html",
        {
            "entry": entry,
            "content": content,
            "spec": spec,
            "graph_preview": _graph_preview(entry)
            if entry.kind == HistoryEntry.Kind.GRAPH
            else None,
            "progress": _entry_progress(entry),
            "kind_label": _entry_kind_label(entry),
            "title": _entry_title(entry),
            "pdf_url": reverse("history_pdf", args=[entry.pk]),
            "resume_url": reverse("history_resume", args=[entry.pk])
            if entry.status == HistoryEntry.Status.IN_PROGRESS
            else "",
            "restore_url": reverse("history_restore", args=[entry.pk])
            if entry.status == HistoryEntry.Status.COMPLETE
            else "",
            "delete_url": reverse("history_delete", args=[entry.pk]),
        },
    )


@login_required
def history_delete(request, pk: int):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    delete_entry(entry)
    messages.success(request, "History entry deleted.")
    return redirect("history")


@login_required
def history_clear(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    deleted = delete_all_entries(request.user)
    if deleted:
        noun = "entry" if deleted == 1 else "entries"
        messages.success(request, f"Deleted {deleted} history {noun}.")
    else:
        messages.info(request, "There was no history to delete.")
    return redirect("history")


@login_required
def history_pdf(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    if entry.pdf:
        try:
            with entry.pdf.open("rb") as pdf_file:
                data = pdf_file.read()
            return FileResponse(
                BytesIO(data),
                as_attachment=True,
                filename=entry.pdf_filename or "history.pdf",
            )
        except OSError:
            pass

    if entry.kind == HistoryEntry.Kind.GRAPH:
        return HttpResponse(
            "Graphs do not have a PDF export in this build.",
            status=400,
        )
    if entry.status != HistoryEntry.Status.COMPLETE:
        return HttpResponse(
            "This session is not complete yet, so there is no PDF to render.",
            status=409,
        )

    content = entry.payload.get("content") or entry.payload.get("problems") or ""
    if not content:
        return HttpResponse("This history entry has no content to render.", status=400)

    from utility_scripts.documents.renderer import DocumentSource
    from utility_scripts.llm.roles import role_model

    metadata = entry.payload.get("metadata") or {}
    inputs = entry.payload.get("inputs") or {}
    try:
        if entry.kind == HistoryEntry.Kind.SOLVER:
            source = DocumentSource(
                content=content,
                kind="solver",
                fallback_title="Step-by-Step Mathematical Solution",
                model=metadata.get("model") or role_model("solver"),
                elapsed_seconds=metadata.get("elapsed_seconds"),
                branch=metadata.get("branch") or inputs.get("branch"),
                techniques=tuple(metadata.get("techniques") or inputs.get("techniques") or []),
                started_at=_as_datetime(metadata.get("started_at") or inputs.get("started_at")),
                finished_at=_as_datetime(metadata.get("finished_at")),
                display_timezone=metadata.get("display_timezone"),
                extract_answers=False,
                problem=inputs.get("problem")
                or inputs.get("transcribed_problem")
                or "",
            )
        else:
            source = DocumentSource(
                content=content,
                kind="generator",
                fallback_title="Generated Mathematics Problem Set",
                model=metadata.get("model") or role_model("generator"),
                elapsed_seconds=metadata.get("elapsed_seconds"),
                started_at=_as_datetime(metadata.get("started_at")),
                finished_at=metadata.get("finished_at"),
                display_timezone=metadata.get("display_timezone"),
                include_solutions=metadata.get("include_solutions")
                if metadata.get("include_solutions") is not None
                else bool(inputs.get("include_solutions")),
                metadata={
                    "concepts": metadata.get("concepts") or inputs.get("concepts") or [],
                    "style": metadata.get("style") or inputs.get("style"),
                    "difficulty": metadata.get("difficulty") or inputs.get("difficulty"),
                    "count": metadata.get("count") or inputs.get("count"),
                },
            )
        pdf_bytes = _render_document(source)
    except Exception as exc:
        return HttpResponse(
            f"Could not render this history PDF: {exc}",
            status=500,
        )

    filename = f"mathllm-history-{entry.pk}.pdf"
    save_pdf(entry, pdf_bytes, filename, "application/pdf")
    return FileResponse(
        BytesIO(pdf_bytes),
        as_attachment=True,
        filename=filename,
    )


def _render_document(source):
    from utility_scripts.documents.latex import LatexRenderer

    return LatexRenderer().render(source)


@login_required
def history_resume(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    if entry.kind == HistoryEntry.Kind.GRAPH:
        return redirect(f"/graph/?history={entry.pk}")
    if entry.kind == HistoryEntry.Kind.SOLVER:
        return redirect(f"/solver/?resume={entry.pk}")
    return redirect(f"/generator/?resume={entry.pk}")


@login_required
def history_restore(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    if entry.kind == HistoryEntry.Kind.GRAPH:
        return redirect(f"/graph/?history={entry.pk}")
    if entry.kind == HistoryEntry.Kind.SOLVER:
        return redirect(f"/solver/?restore={entry.pk}")
    return redirect(f"/generator/?restore={entry.pk}")