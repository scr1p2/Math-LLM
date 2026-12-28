"""Save/resume endpoints for solver and generator sessions."""

import json
import logging
import threading
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, QueryDict
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from mainapp.graph_math import GraphExpressionError, validate_graph_spec
from mainapp.history_service import create_entry, get_entry_for_user, update_entry
from mainapp.models import HistoryEntry
from utility_scripts.generator import generate_events, parse_generator_request
from utility_scripts.llm.control import RunController, get_run, register_run
from utility_scripts.solver import solve_events

logger = logging.getLogger(__name__)

_active_resumes: set[int] = set()
_resume_lock = threading.Lock()


def _resume_active(entry_id: int) -> bool:
    with _resume_lock:
        return entry_id in _active_resumes


def _mark_resume_active(entry_id: int) -> None:
    with _resume_lock:
        _active_resumes.add(entry_id)


def _clear_resume_active(entry_id: int) -> None:
    with _resume_lock:
        _active_resumes.discard(entry_id)


def _json_body(request) -> dict[str, Any]:
    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _cancel_run(run_id: str) -> None:
    controller = get_run(run_id) if run_id else None
    if controller is not None and not controller.is_closed():
        controller.cancel()


@require_POST
def cancel_run(request):
    run_id = (request.POST.get("run_id") or "").strip()
    if not run_id:
        return JsonResponse({"error": "A run id is required."}, status=400)
    _cancel_run(run_id)
    return JsonResponse({"ok": True})


def _upsert(
    *,
    user,
    entry_id: str | int | None,
    kind: str,
    payload: dict[str, Any],
    checkpoint: dict[str, Any] | None,
    complete: bool,
):
    from mainapp.history_service import upsert_entry

    return upsert_entry(
        user=user,
        entry_id=int(entry_id) if entry_id not in (None, "") else None,
        kind=kind,
        payload=payload,
        checkpoint=None if complete else checkpoint,
        status=(
            HistoryEntry.Status.COMPLETE
            if complete
            else HistoryEntry.Status.IN_PROGRESS
        ),
    )


@login_required
def save_solver_progress(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    data = _json_body(request)
    content = data.get("content") or ""
    reasoning = data.get("reasoning") or ""
    if len(content) > 1_500_000 or len(reasoning) > 1_500_000:
        return JsonResponse(
            {"error": "Saved content is too large.", "code": "content_too_large"},
            status=413,
        )
    run_id = data.get("run_id") or ""
    _cancel_run(run_id)

    inputs = data.get("inputs") or {}
    metadata = data.get("metadata") or {}
    complete = bool(data.get("complete"))
    payload = {
        "inputs": inputs,
        "content": content,
        "metadata": metadata,
        "completed": complete,
        "kind": "solver",
    }
    checkpoint = {
        "kind": "solver",
        "inputs": inputs,
        "metadata": metadata,
        "content": content,
        "reasoning": reasoning,
    }
    try:
        entry = _upsert(
            user=request.user,
            entry_id=data.get("entry_id"),
            kind=HistoryEntry.Kind.SOLVER,
            payload=payload,
            checkpoint=checkpoint,
            complete=complete,
        )
    except Exception:
        logger.exception("history.save.solver.failed")
        return JsonResponse(
            {"error": "Could not save this solve.", "code": "save_failed"},
            status=500,
        )
    logger.info(
        "history.saved kind=solver entry=%s complete=%s chars=%s",
        entry.pk,
        complete,
        len(content),
    )
    return JsonResponse(
        {
            "ok": True,
            "entry_id": entry.pk,
            "status": entry.status,
            "title": entry.title,
        }
    )


@login_required
def save_generator_progress(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    data = _json_body(request)
    completed_parts = data.get("completed_parts") or []
    if not isinstance(completed_parts, list):
        return JsonResponse(
            {"error": "completed_parts must be a list.", "code": "invalid_parts"},
            status=400,
        )
    completed_parts = [str(part) for part in completed_parts]
    next_batch = int(data.get("next_batch") or len(completed_parts))
    batch_size = int(data.get("batch_size") or 1)
    run_id = data.get("run_id") or ""
    _cancel_run(run_id)

    inputs = data.get("inputs") or {}
    metadata = data.get("metadata") or {}
    complete = bool(data.get("complete"))
    content = "\n\n".join(part for part in completed_parts if part.strip())
    payload = {
        "inputs": inputs,
        "content": content,
        "completed_parts": completed_parts,
        "next_batch": next_batch,
        "batch_size": batch_size,
        "metadata": metadata,
        "completed": complete,
        "kind": "generator",
    }
    checkpoint = {
        "kind": "generator",
        "inputs": inputs,
        "metadata": metadata,
        "completed_parts": completed_parts,
        "next_batch": next_batch,
        "batch_size": batch_size,
    }
    try:
        entry = _upsert(
            user=request.user,
            entry_id=data.get("entry_id"),
            kind=HistoryEntry.Kind.GENERATOR,
            payload=payload,
            checkpoint=checkpoint,
            complete=complete,
        )
    except Exception:
        logger.exception("history.save.generator.failed")
        return JsonResponse(
            {"error": "Could not save this problem set.", "code": "save_failed"},
            status=500,
        )
    logger.info(
        "history.saved kind=generator entry=%s complete=%s batches=%s",
        entry.pk,
        complete,
        next_batch,
    )
    return JsonResponse(
        {
            "ok": True,
            "entry_id": entry.pk,
            "status": entry.status,
            "title": entry.title,
        }
    )


def _resume_inputs(checkpoint: dict, payload: dict) -> dict:
    return checkpoint.get("inputs") or payload.get("inputs") or {}


def _resume_metadata(checkpoint: dict, payload: dict) -> dict:
    return checkpoint.get("metadata") or payload.get("metadata") or {}


def _track_solver_resume(events, entry: HistoryEntry, checkpoint: dict):
    content_parts = [checkpoint.get("content") or entry.payload.get("content") or ""]
    reasoning_parts = [checkpoint.get("reasoning") or ""]
    metadata = _resume_metadata(checkpoint, entry.payload)
    for event in events:
        yield event
        if event.type == "content":
            content_parts.append(event.text or "")
        elif event.type == "reasoning":
            reasoning_parts.append(event.text or "")
        elif event.type == "replace":
            channel = (event.payload or {}).get("channel", "content")
            text = (event.payload or {}).get("text") or ""
            if channel == "reasoning":
                reasoning_parts = [text]
            else:
                content_parts = [text]
        elif event.type == "done" and (event.payload or {}).get("complete"):
            final_content = "".join(content_parts)
            final_reasoning = "".join(reasoning_parts)
            metadata = {
                **metadata,
                "completed_at": timezone.now().isoformat(),
            }
            update_entry(
                entry,
                payload={
                    **entry.payload,
                    "content": final_content,
                    "completed": True,
                    "metadata": metadata,
                },
                checkpoint=None,
                status=HistoryEntry.Status.COMPLETE,
            )
        elif event.type == "done":
            final_content = "".join(content_parts)
            final_reasoning = "".join(reasoning_parts)
            update_entry(
                entry,
                payload={
                    **entry.payload,
                    "content": final_content,
                    "completed": False,
                },
                checkpoint={
                    **checkpoint,
                    "content": final_content,
                    "reasoning": final_reasoning,
                },
                status=HistoryEntry.Status.IN_PROGRESS,
            )


def _track_generator_resume(events, entry: HistoryEntry, checkpoint: dict):
    completed_parts = list(checkpoint.get("completed_parts") or [])
    next_batch = int(checkpoint.get("next_batch") or len(completed_parts))
    batch_size = int(checkpoint.get("batch_size") or 1)
    metadata = _resume_metadata(checkpoint, entry.payload)
    final_text = ""
    for event in events:
        yield event
        if event.type == "batch_complete":
            payload = event.payload or {}
            text = payload.get("text") or ""
            if text:
                completed_parts.append(text)
                next_batch = len(completed_parts)
        elif event.type == "replace" and (event.payload or {}).get("channel") == "content":
            final_text = event.payload.get("text") or ""
        elif event.type == "done" and (event.payload or {}).get("complete"):
            content = final_text or "\n\n".join(completed_parts)
            metadata = {
                **metadata,
                "completed_at": timezone.now().isoformat(),
            }
            update_entry(
                entry,
                payload={
                    **entry.payload,
                    "content": content,
                    "completed_parts": completed_parts,
                    "next_batch": len(completed_parts),
                    "completed": True,
                    "metadata": metadata,
                },
                checkpoint=None,
                status=HistoryEntry.Status.COMPLETE,
            )
        elif event.type == "done":
            update_entry(
                entry,
                payload={
                    **entry.payload,
                    "content": final_text or "\n\n".join(completed_parts),
                    "completed_parts": completed_parts,
                    "next_batch": len(completed_parts),
                    "completed": False,
                },
                checkpoint={
                    **checkpoint,
                    "completed_parts": completed_parts,
                    "next_batch": len(completed_parts),
                },
                status=HistoryEntry.Status.IN_PROGRESS,
            )


@login_required
def resume_solver(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    entry_id = request.POST.get("entry_id") or ""
    if not entry_id:
        return JsonResponse({"error": "An entry id is required."}, status=400)
    entry = get_object_or_404(HistoryEntry, pk=entry_id, user=request.user)
    if entry.status != HistoryEntry.Status.IN_PROGRESS:
        return JsonResponse(
            {"error": "This solve is not resumable.", "code": "not_resumable"},
            status=409,
        )
    checkpoint = entry.checkpoint or {}
    inputs = _resume_inputs(checkpoint, entry.payload)
    metadata = _resume_metadata(checkpoint, entry.payload)
    problem = inputs.get("problem") or inputs.get("transcribed_problem") or ""
    if not problem:
        return JsonResponse(
            {"error": "This saved solve has no problem to continue.", "code": "missing_problem"},
            status=400,
        )
    controller = RunController()
    register_run(controller)
    events = solve_events(
        problem,
        branch=inputs.get("branch") or "",
        techniques=tuple(inputs.get("techniques") or []),
        additional_technique=inputs.get("additional_technique") or "",
        source=inputs.get("source") or "text",
        cancellation_event=controller.cancellation_event,
        run_controller=controller,
        resume_content=checkpoint.get("content") or entry.payload.get("content") or "",
        resume_reasoning=checkpoint.get("reasoning") or "",
        skip_validation=True,
        deep_reasoning=bool(metadata.get("deep_reasoning")),
    )
    return _stream_resume(
        request,
        _track_solver_resume(events, entry, checkpoint),
        f"{metadata.get('model') or 'The model'} is continuing the saved solution...",
        controller.cancellation_event,
    )


@login_required
def resume_generator(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    entry_id = request.POST.get("entry_id") or ""
    if not entry_id:
        return JsonResponse({"error": "An entry id is required."}, status=400)
    entry = get_object_or_404(HistoryEntry, pk=entry_id, user=request.user)
    if entry.status != HistoryEntry.Status.IN_PROGRESS:
        return JsonResponse(
            {"error": "This generation is not resumable.", "code": "not_resumable"},
            status=409,
        )
    checkpoint = entry.checkpoint or {}
    payload = entry.payload or {}
    inputs = _resume_inputs(checkpoint, payload)
    metadata = _resume_metadata(checkpoint, payload)
    completed_parts = list(checkpoint.get("completed_parts") or payload.get("completed_parts") or [])
    next_batch = int(checkpoint.get("next_batch") or payload.get("next_batch") or len(completed_parts))
    batch_size = int(checkpoint.get("batch_size") or payload.get("batch_size") or 1)
    try:
        post = QueryDict(mutable=True)
        post.setlist("concepts", inputs.get("concepts") or [])
        post["style"] = inputs.get("style") or "mixed"
        post["difficulty"] = inputs.get("difficulty") or "medium"
        post["count"] = str(inputs.get("count") or 1)
        post["include_solutions"] = "on" if inputs.get("include_solutions") else "off"
        post["deep_reasoning"] = "on" if metadata.get("deep_reasoning") else "off"
        generator_request = parse_generator_request(post)
    except Exception:
        logger.exception("history.resume.generator.invalid_request")
        return JsonResponse(
            {"error": "This saved problem set has invalid options.", "code": "invalid_options"},
            status=400,
        )
    controller = RunController()
    register_run(controller)
    events = generate_events(
        generator_request,
        cancellation_event=controller.cancellation_event,
        existing_parts=completed_parts,
        start_batch=next_batch,
    )
    return _stream_resume(
        request,
        _track_generator_resume(events, entry, checkpoint),
        "The model is continuing the saved problem set...",
        controller.cancellation_event,
    )


def _stream_resume(request, events, progress_message, cancellation_event):
    from mainapp.views import _stream_response

    return _stream_response(request, events, progress_message, cancellation_event)


@login_required
def history_resume_data(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    checkpoint = entry.checkpoint or {}
    payload = entry.payload or {}
    if entry.kind == HistoryEntry.Kind.SOLVER:
        content = checkpoint.get("content") or payload.get("content") or ""
        reasoning = checkpoint.get("reasoning") or ""
        completed_parts = []
        next_batch = 0
        batch_size = 1
    else:
        content = checkpoint.get("content") or payload.get("content") or ""
        reasoning = ""
        completed_parts = list(checkpoint.get("completed_parts") or payload.get("completed_parts") or [])
        next_batch = int(checkpoint.get("next_batch") or payload.get("next_batch") or len(completed_parts))
        batch_size = int(checkpoint.get("batch_size") or payload.get("batch_size") or 1)
    return JsonResponse(
        {
            "entry_id": entry.pk,
            "kind": entry.kind,
            "status": entry.status,
            "title": entry.title,
            "inputs": _resume_inputs(checkpoint, payload),
            "metadata": _resume_metadata(checkpoint, payload),
            "content": content,
            "reasoning": reasoning,
            "completed_parts": completed_parts,
            "next_batch": next_batch,
            "batch_size": batch_size,
            "spec": payload.get("spec") or payload.get("inputs", {}).get("spec"),
        }
    )


@login_required
def history_resume_data(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    checkpoint = entry.checkpoint or {}
    payload = entry.payload or {}
    if entry.kind == HistoryEntry.Kind.SOLVER:
        content = checkpoint.get("content") or payload.get("content") or ""
        reasoning = checkpoint.get("reasoning") or ""
        completed_parts = []
        next_batch = 0
        batch_size = 1
    else:
        content = checkpoint.get("content") or payload.get("content") or ""
        reasoning = ""
        completed_parts = list(checkpoint.get("completed_parts") or payload.get("completed_parts") or [])
        next_batch = int(checkpoint.get("next_batch") or payload.get("next_batch") or len(completed_parts))
        batch_size = int(checkpoint.get("batch_size") or payload.get("batch_size") or 1)
    return JsonResponse(
        {
            "entry_id": entry.pk,
            "kind": entry.kind,
            "status": entry.status,
            "title": entry.title,
            "inputs": _resume_inputs(checkpoint, payload),
            "metadata": _resume_metadata(checkpoint, payload),
            "content": content,
            "reasoning": reasoning,
            "completed_parts": completed_parts,
            "next_batch": next_batch,
            "batch_size": batch_size,
        }
    )


def graph_page(request):
    from django.shortcuts import render

    return render(request, "mainapp/graph.html")


@login_required
def save_graph(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    data = _json_body(request)
    spec = data.get("spec") or data
    if not isinstance(spec, dict):
        return JsonResponse({"error": "spec must be an object.", "code": "invalid_spec"}, status=400)
    try:
        validate_graph_spec(spec)
    except GraphExpressionError as exc:
        return JsonResponse(
            {"error": str(exc), "code": "invalid_spec"},
            status=400,
        )
    try:
        entry = create_entry(
            user=request.user,
            kind=HistoryEntry.Kind.GRAPH,
            payload={
                "inputs": {},
                "spec": spec,
                "content": "",
                "metadata": {},
                "kind": "graph",
            },
            checkpoint=None,
            status=HistoryEntry.Status.COMPLETE,
            title=None,
        )
    except Exception:
        logger.exception("history.save.graph.failed")
        return JsonResponse(
            {"error": "Could not save this graph.", "code": "save_failed"},
            status=500,
        )
    logger.info("history.saved kind=graph entry=%s expressions=%s", entry.pk, len(spec.get("expressions") or []))
    return JsonResponse(
        {
            "ok": True,
            "entry_id": entry.pk,
            "status": entry.status,
            "title": entry.title,
        }
    )


@login_required
def load_graph(request, pk: int):
    entry = get_object_or_404(HistoryEntry, pk=pk, user=request.user)
    if entry.kind != HistoryEntry.Kind.GRAPH:
        return JsonResponse({"error": "Not a graph entry.", "code": "not_graph"}, status=409)
    spec = (entry.payload or {}).get("spec")
    if not isinstance(spec, dict):
        return JsonResponse({"error": "This graph has no saved spec.", "code": "missing_spec"}, status=409)
    return JsonResponse({"entry_id": entry.pk, "status": entry.status, "spec": spec})