"""HTTP views, including the asynchronous request dispatcher for solver actions."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from queue import Empty, Queue
from threading import Event, Semaphore, Thread
from typing import Any

from django.conf import settings
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseNotAllowed,
    JsonResponse,
    StreamingHttpResponse,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.clickjacking import xframe_options_sameorigin

from utility_scripts.curriculum import (
    ALL_CONCEPTS,
    DIFFICULTIES,
    MATH_BRANCHES,
    MATH_CONCEPT_GROUPS,
    PROBLEM_STYLES,
)
from utility_scripts.documents.renderer import DocumentSource
from utility_scripts.events import FeatureEvent, event_to_payload
from utility_scripts.filenames import (
    DocumentMetadata,
    build_document_filename,
    content_disposition,
)
from utility_scripts.generation_store import load_generation
from utility_scripts.generator import generate_events, parse_generator_request
from utility_scripts.latex_contract import LatexValidationError
from utility_scripts.llm.control import (
    MAX_FEEDBACK_LENGTH,
    RunController,
    get_run,
    register_run,
    unregister_run,
)
from utility_scripts.llm.roles import role_model
from utility_scripts.pdf_store import load_pdf, stash_pdf
from utility_scripts.prompts.repository import strip_completion_marker
from utility_scripts.solver import (
    process_image_events,
    solve_events,
)
from mainapp.forms import (
    SolverImageForm,
    SolverRequestForm,
    first_solver_error,
)
from mainapp.history_views import (
    history_clear,
    history_delete,
    history_detail,
    history_list,
    history_pdf,
    history_resume,
    history_restore,
)

logger = logging.getLogger(__name__)
STREAM_PROGRESS_INTERVAL_SECONDS = 5
MAX_PDF_CONTENT_CHARS = 200_000
MAX_WORKFLOW_ELAPSED_SECONDS = 6 * 3600


def _parse_started_at(raw_value: str | None):
    """Parse the browser-supplied workflow start timestamp."""
    if not raw_value:
        return None
    try:
        parsed = parse_datetime(raw_value)
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _workflow_elapsed_seconds(raw_started_at: str | None) -> float | None:
    """Return the elapsed time since the browser started the workflow."""
    started_at = _parse_started_at(raw_started_at)
    if started_at is None:
        return None
    elapsed = (timezone.now() - started_at).total_seconds()
    if elapsed < 0:
        return 0.0
    if elapsed > MAX_WORKFLOW_ELAPSED_SECONDS:
        # A stale or clock-skewed start should not produce a misleading value.
        return None
    return round(elapsed, 2)


def _sanitized_branch(raw_branch: str | None) -> str | None:
    return raw_branch if raw_branch in MATH_BRANCHES else None


def _sanitized_techniques(raw_techniques, branch: str | None) -> tuple[str, ...]:
    if not branch:
        return ()
    allowed = set(MATH_BRANCHES.get(branch, ()))
    unique = []
    for technique in raw_techniques:
        if technique in allowed and technique not in unique:
            unique.append(technique)
        if len(unique) >= settings.MAX_SOLVER_TECHNIQUES:
            break
    return tuple(unique)


def _sanitized_source(raw_source: str | None) -> str:
    return "image" if (raw_source or "").strip().lower() == "image" else "text"


def _generator_include_solutions(post) -> bool | None:
    """Parse the generator's solution mode without failing an export."""
    include_raw = post.get("include_solutions")
    if include_raw is None:
        return None
    return include_raw.strip().lower() in {"on", "true", "1", "yes"}


def _generator_pdf_metadata(post, started_at) -> DocumentMetadata:
    """Collect generator selections without failing an already-rendered export."""
    concepts = tuple(
        concept for concept in post.getlist("concepts") if concept in ALL_CONCEPTS
    )[: settings.GENERATOR_MAX_CONCEPTS]
    style = post.get("style")
    difficulty = post.get("difficulty")
    count = None
    try:
        parsed_count = int(post.get("count") or "")
    except (TypeError, ValueError):
        parsed_count = None
    if parsed_count is not None:
        count = min(max(parsed_count, 1), settings.GENERATOR_MAX_PROBLEMS)
    include_solutions = _generator_include_solutions(post)

    return DocumentMetadata(
        kind="generator",
        concepts=concepts,
        style=style if style in PROBLEM_STYLES else None,
        difficulty=difficulty if difficulty in DIFFICULTIES else None,
        count=count,
        include_solutions=include_solutions,
        created_at=started_at,
    )


def _serialize_feature_event(event: Any) -> dict:
    """Normalize tuple and structured events into one JSON-safe payload."""
    payload = event_to_payload(event)
    if payload.get("type") == "error":
        payload.setdefault(
            "error",
            payload.get("text") or "The model reported an error.",
        )
    return payload


def _terminal_payload(payload: dict) -> bool:
    """Return whether a stream payload ends the workflow."""
    return payload.get("type") in {"done", "error"}


def _with_run_metadata(events: Iterator[Any], controller: RunController) -> Iterator[Any]:
    """Attach the active run id to the first event and release the run on exit."""
    sent_run_id = False
    iterator = iter(events)
    try:
        for event in iterator:
            if not sent_run_id:
                sent_run_id = True
                if isinstance(event, FeatureEvent):
                    payload = dict(event.payload)
                    payload.setdefault("run_id", controller.run_id)
                    event = FeatureEvent(event.type, event.text, payload)
                elif isinstance(event, tuple) and len(event) >= 2:
                    payload = (
                        dict(event[2])
                        if len(event) > 2 and isinstance(event[2], dict)
                        else {}
                    )
                    payload.setdefault("run_id", controller.run_id)
                    event = (event[0], event[1], payload)
                elif isinstance(event, dict):
                    event = {**event}
                    event.setdefault("run_id", controller.run_id)
            yield event
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # pragma: no cover - cleanup failure
                logger.exception("Failed to close a solver run event stream")
        controller.close()
        unregister_run(controller.run_id)


def _incomplete_done_payload(reason: str = "incomplete_stream") -> dict:
    """Describe a stream that ended without a successful completion event."""
    return {
        "type": "done",
        "complete": False,
        "reason": reason,
        "error": "The model stream ended before the response was complete.",
    }


def _heartbeat_payload(progress_message: str, started_at: float) -> dict:
    """Describe a still-running step without repeating a frozen message."""
    return {
        "type": "progress",
        "stage": "waiting",
        "elapsed_seconds": round(time.monotonic() - started_at, 1),
        "text": progress_message,
    }


def _pdf_error_response(
    code: str,
    message: str,
    filename: str,
    *,
    status: int = 422,
    retryable: bool = False,
):
    """Return a structured, user-facing PDF failure."""
    return JsonResponse(
        {
            "code": code,
            "error": message,
            "filename": filename,
            "retryable": retryable,
        },
        status=status,
    )


def _classify_pdf_failure(exc: BaseException):
    """Normalize a renderer/compiler failure into a structured error."""
    from utility_scripts.documents.errors import classify_document_error

    if isinstance(exc, LatexValidationError):
        return classify_document_error(ValueError(str(exc)))
    return classify_document_error(exc)


def _pdf_failure_response(exc: BaseException, filename: str):
    """Map a renderer/compiler failure to a stable error code."""
    failure = _classify_pdf_failure(exc)
    return _pdf_error_response(
        failure.code,
        failure.message,
        filename,
        status=failure.status,
        retryable=failure.retryable,
    )


def _render_document(source: DocumentSource) -> bytes:
    """Render a validated document through the replaceable adapter.

    The renderer is resolved at call time so deployments (and tests) can swap
    in another backend without editing the HTTP views.
    """
    from utility_scripts.documents.latex import LatexRenderer

    return LatexRenderer().render(source)


def _export_content(
    post,
    field_name: str,
    *,
    kind: str,
    filename: str,
) -> tuple[str | None, JsonResponse | None]:
    """Resolve PDF source text from a stored completion or posted content.

    A stored token is authoritative: it can only be created for a validated,
    complete generation.  The legacy posted-text path remains available, but an
    explicit ``generation_complete=false`` marker is always rejected.
    """
    complete_flag = (post.get("generation_complete") or "").strip().lower()
    explicitly_complete = complete_flag in {"true", "1", "yes", "on"}
    posted_content = (post.get(field_name) or "").strip()
    token = (post.get("result_token") or "").strip()
    if token:
        stored = load_generation(token)
        if stored is None:
            # Storage is intentionally short-lived.  The browser already
            # received a completed, validated document, so accept that copy
            # only when the client explicitly marks it complete.
            if explicitly_complete and posted_content:
                content, _ = strip_completion_marker(posted_content)
                return content, None
            return None, _pdf_error_response(
                "RESULT_EXPIRED",
                "This generated result has expired. Please generate it again.",
                filename,
                status=400,
                retryable=True,
            )
        if stored.get("kind") != kind:
            return None, _pdf_error_response(
                "RESULT_MISMATCH",
                "This generated result does not belong to this PDF.",
                filename,
                status=400,
            )
        if not stored.get("complete"):
            return None, _pdf_error_response(
                "INCOMPLETE_GENERATION",
                "The generated content is incomplete, so it cannot be rendered "
                "as a PDF. Please generate it again.",
                filename,
                status=409,
                retryable=True,
            )
        content, _ = strip_completion_marker(str(stored.get("content") or ""))
        return content, None

    if complete_flag in {"false", "0", "no", "off"}:
        return None, _pdf_error_response(
            "INCOMPLETE_GENERATION",
            "The generated content is incomplete, so it cannot be rendered as "
            "a PDF. Please generate it again.",
            filename,
            status=409,
            retryable=True,
        )
    content, _ = strip_completion_marker(posted_content)
    return content, None


async def _stream_feature_events(
    events: Iterator[Any],
    progress_message: str,
    cancellation_event: Event,
) -> AsyncIterator[str]:
    """Encode model events for ASGI while allowing disconnected clients to cancel."""
    event_queue: Queue[tuple[str, Any]] = Queue()
    event_demand = Semaphore(0)
    _start_event_producer(events, event_queue, event_demand, cancellation_event)
    terminal = False
    stream_started_at = time.monotonic()
    try:
        while True:
            event_demand.release()
            while True:
                try:
                    item_type, value = await asyncio.to_thread(
                        event_queue.get,
                        True,
                        STREAM_PROGRESS_INTERVAL_SECONDS,
                    )
                    break
                except Empty:
                    payload = _heartbeat_payload(
                        progress_message,
                        stream_started_at,
                    )
                    yield f"data: {json.dumps(payload)}\n\n"

            if item_type == "done":
                payload = _incomplete_done_payload()
                terminal = True
                logger.info("feature.stream.incomplete transport=asgi")
                yield f"data: {json.dumps(payload)}\n\n"
                return
            if item_type == "error":
                terminal = True
                if isinstance(value, Exception):
                    logger.error(
                        "Feature event stream failed: %s",
                        value,
                        exc_info=(type(value), value, value.__traceback__),
                    )
                yield f"data: {json.dumps({'type': 'error', 'error': str(value)})}\n\n"
                return

            payload = _serialize_feature_event(value)
            yield f"data: {json.dumps(payload)}\n\n"
            if _terminal_payload(payload):
                terminal = True
                if payload.get("type") == "done":
                    logger.info(
                        "feature.stream.complete transport=asgi complete=%s",
                        payload.get("complete"),
                    )
                return
    finally:
        if not terminal:
            logger.info(
                "feature.stream.client_disconnected transport=asgi "
                "cancellation_requested=true; closing model event stream"
            )
        cancellation_event.set()


def _start_event_producer(
    events: Iterator[Any],
    event_queue: Queue[tuple[str, Any]],
    event_demand: Semaphore,
    cancellation_event: Event,
) -> None:
    """Consume a model iterator off-thread and close it when the client disconnects."""
    def produce_events() -> None:
        iterator = iter(events)
        try:
            while not cancellation_event.is_set():
                if not event_demand.acquire(timeout=0.1):
                    continue
                if cancellation_event.is_set():
                    break
                try:
                    event = next(iterator)
                except StopIteration:
                    break
                if not cancellation_event.is_set():
                    event_queue.put(("event", event))
        except Exception as exc:  # pragma: no cover - surfaced to the browser
            if not cancellation_event.is_set():
                event_queue.put(("error", exc))
        finally:
            try:
                close = getattr(iterator, "close", None)
                if close is not None:
                    close()
            except Exception as exc:  # pragma: no cover - cleanup failure
                if not cancellation_event.is_set():
                    event_queue.put(("error", exc))
                else:
                    logger.exception("Failed to close a cancelled solver event stream")
            finally:
                event_queue.put(("done", None))

    Thread(target=produce_events, daemon=True).start()


def _stream_feature_events_sync(
    events: Iterator[Any],
    progress_message: str,
    cancellation_event: Event,
) -> Iterator[str]:
    """Bridge blocking model calls to a synchronous WSGI stream with heartbeats."""
    event_queue: Queue[tuple[str, Any]] = Queue()
    event_demand = Semaphore(0)
    _start_event_producer(events, event_queue, event_demand, cancellation_event)
    terminal = False
    stream_started_at = time.monotonic()

    try:
        while True:
            event_demand.release()
            while True:
                try:
                    item_type, value = event_queue.get(
                        timeout=STREAM_PROGRESS_INTERVAL_SECONDS
                    )
                    break
                except Empty:
                    payload = _heartbeat_payload(
                        progress_message,
                        stream_started_at,
                    )
                    yield f"data: {json.dumps(payload)}\n\n"

            if item_type == "done":
                payload = _incomplete_done_payload()
                terminal = True
                logger.info("feature.stream.incomplete transport=wsgi")
                yield f"data: {json.dumps(payload)}\n\n"
                return
            if item_type == "error":
                terminal = True
                if isinstance(value, Exception):
                    logger.error(
                        "Feature event stream failed: %s",
                        value,
                        exc_info=(type(value), value, value.__traceback__),
                    )
                yield f"data: {json.dumps({'type': 'error', 'error': str(value)})}\n\n"
                return

            payload = _serialize_feature_event(value)
            yield f"data: {json.dumps(payload)}\n\n"
            if _terminal_payload(payload):
                terminal = True
                if payload.get("type") == "done":
                    logger.info(
                        "feature.stream.complete transport=wsgi complete=%s",
                        payload.get("complete"),
                    )
                return
    finally:
        if not terminal:
            logger.info(
                "feature.stream.client_disconnected transport=wsgi "
                "cancellation_requested=true; closing model event stream"
            )
        cancellation_event.set()


def _stream_response(
    request,
    events: Iterator[tuple[str, str]],
    progress_message: str,
    cancellation_event: Event,
) -> StreamingHttpResponse:
    streaming_content = (
        _stream_feature_events(events, progress_message, cancellation_event)
        if hasattr(request, "scope")
        else _stream_feature_events_sync(events, progress_message, cancellation_event)
    )
    response = StreamingHttpResponse(
        streaming_content,
        content_type="text/event-stream",
    )
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def health(request):
    """Report liveness without touching the database or Ollama."""
    if request.method not in {"GET", "HEAD"}:
        return HttpResponseNotAllowed(["GET", "HEAD"])
    return JsonResponse({"status": "ok"})


def homepage(request):
    """Render the application's landing page."""
    logger.info("page.homepage.render method=%s", request.method)
    return render(request, 'mainapp/homepage.html')


def about(request):
    """Render the page describing the application."""
    logger.info("page.about.render method=%s", request.method)
    return render(request, 'mainapp/about.html')


def llms(request):
    """Render the page listing the language models used by the application."""
    logger.info("page.llms.render method=%s", request.method)
    return render(
        request,
        "mainapp/llms.html",
        {
            "vision_model": settings.OLLAMA_VISION_MODEL,
            "text_model": settings.OLLAMA_TEXT_MODEL,
            "generator_model": settings.OLLAMA_GENERATOR_MODEL,
        },
    )


def generator(request):
    """Render the problem generator form."""
    logger.info("page.generator.render method=%s", request.method)
    return render(
        request,
        "mainapp/generator.html",
        {
            "concept_groups": MATH_CONCEPT_GROUPS,
            "styles": PROBLEM_STYLES,
            "difficulties": DIFFICULTIES,
            "max_problems": settings.GENERATOR_MAX_PROBLEMS,
            "max_concepts": settings.GENERATOR_MAX_CONCEPTS,
        },
    )


async def generator_generate(request):
    """Validate selections and stream generated problems as SSE."""
    if request.method != "POST":
        logger.warning("generator.request.rejected method=%s", request.method)
        return HttpResponseNotAllowed(["POST"])

    try:
        generator_request = parse_generator_request(request.POST)
    except ValueError as exc:
        logger.warning("generator.request_rejected reason=%s", exc)
        return JsonResponse({"error": str(exc)}, status=400)

    logger.info(
        "generator.request.begin style=%s difficulty=%s count=%s concepts=%s",
        generator_request.style,
        generator_request.difficulty,
        generator_request.count,
        len(generator_request.concepts),
    )
    cancellation_event = Event()
    return _stream_response(
        request,
        generate_events(
            generator_request,
            cancellation_event=cancellation_event,
        ),
        "The model is writing the problem set; waiting for its next chunk...",
        cancellation_event,
    )


async def solver(request):
    """Serve the solver page and dispatch its read, solve, and PDF requests.

    GET renders the interface; POST selects an operation using the submitted
    ``action`` field. Model output is delivered as server-sent events, while
    synchronous PDF compilation runs in a worker thread.
    """
    if request.method != "POST":
        if request.method == "GET":
            logger.info("page.solver.render method=GET")
            # Resolve the session user through the async auth API before
            # rendering; the base template accesses request.user, and a lazy
            # lookup here would raise SynchronousOnlyOperation in an async view.
            request.user = await request.auser()
            return render(
                request,
                "mainapp/solver.html",
                {
                    "branches": MATH_BRANCHES,
                    "max_techniques": settings.MAX_SOLVER_TECHNIQUES,
                    "max_problem_chars": settings.MAX_SOLVER_PROBLEM_CHARS,
                },
            )
        logger.warning("solver.request.rejected method=%s", request.method)
        return HttpResponseNotAllowed(["GET", "POST"])

    try:
        action = request.POST.get("action")
        logger.info("solver.request.begin action=%s", action or "missing")

        # Stream the transcription once so the live log and solve request share it.
        if action == "read":
            form = SolverImageForm(request.POST, request.FILES)
            if not form.is_valid():
                message = first_solver_error(form)
                logger.warning("solver.image_rejected reason=%s", message)
                return JsonResponse({"error": message}, status=400)

            uploaded_file = form.cleaned_data["fileInput"]
            logger.info(
                "solver.image_transcription.begin upload_size_bytes=%s",
                uploaded_file.size,
            )
            cancellation_event = Event()
            return _stream_response(
                request,
                process_image_events(uploaded_file, cancellation_event=cancellation_event),
                "Image model is still processing the image...",
                cancellation_event,
            )

        # Validate selections and let the classifier gate the solution stream.
        if action == "solve":
            form = SolverRequestForm(request.POST)
            if not form.is_valid():
                message = first_solver_error(form)
                logger.warning("solver.solution_rejected reason=%s", message)
                return JsonResponse({"error": message}, status=400)

            data = form.cleaned_data
            problem = data["problem"]
            branch = data["branch"]
            techniques = tuple(data["techniques"])
            additional_technique = data.get("additional_technique", "")
            source = data.get("source") or "text"

            solver_model = role_model("solver")
            logger.info(
                "solver.solution.begin model=%s source=%s branch=%s techniques=%s "
                "problem_length=%s",
                solver_model,
                source,
                branch,
                len(techniques),
                len(problem),
            )
            cancellation_event = Event()
            controller = RunController(cancellation_event=cancellation_event)
            register_run(controller)
            events = _with_run_metadata(
                solve_events(
                    problem,
                    branch=branch,
                    techniques=techniques,
                    additional_technique=additional_technique,
                    source=source,
                    deep_reasoning=data.get("deep_reasoning", False),
                    cancellation_event=cancellation_event,
                    run_controller=controller,
                ),
                controller,
            )
            return _stream_response(
                request,
                events,
                f"{solver_model} is reasoning; waiting for its next answer chunk...",
                cancellation_event,
            )

        # Render the solution as a PDF response for inline viewing.
        if action == "pdf":
            branch = _sanitized_branch(request.POST.get("branch"))
            techniques = _sanitized_techniques(
                request.POST.getlist("techniques"),
                branch,
            )
            source = _sanitized_source(request.POST.get("source"))
            requested_started_at = _parse_started_at(
                request.POST.get("started_at")
            )
            finished_at = timezone.now()
            created_at = requested_started_at or finished_at
            filename = build_document_filename(
                DocumentMetadata(
                    kind="solver",
                    source=source,
                    branch=branch,
                    techniques=techniques,
                    created_at=created_at,
                )
            )

            solution, pdf_error = _export_content(
                request.POST,
                "solution",
                kind="solver",
                filename=filename,
            )
            if pdf_error is not None:
                logger.warning("solver.pdf_rejected reason=incomplete_generation")
                return pdf_error
            assert solution is not None
            if not solution:
                logger.warning("solver.pdf_rejected reason=empty_solution")
                return _pdf_error_response(
                    "EMPTY_OUTPUT",
                    "No solution was provided to generate a PDF.",
                    filename,
                    status=400,
                    retryable=True,
                )
            problem = (
                request.POST.get("problem")
                or request.POST.get("problem_text")
                or ""
            ).strip()
            if len(problem) > MAX_PDF_CONTENT_CHARS:
                logger.warning(
                    "solver.pdf_rejected reason=problem_too_large length=%s",
                    len(problem),
                )
                return _pdf_error_response(
                    "CONTENT_TOO_LARGE",
                    "The problem is too large to render as a PDF.",
                    filename,
                    status=400,
                    retryable=True,
                )
            if len(solution) > MAX_PDF_CONTENT_CHARS:
                logger.warning(
                    "solver.pdf_rejected reason=content_too_large length=%s",
                    len(solution),
                )
                return _pdf_error_response(
                    "CONTENT_TOO_LARGE",
                    "The solution is too large to render as a PDF.",
                    filename,
                    status=400,
                )

            elapsed_seconds = _workflow_elapsed_seconds(
                request.POST.get("started_at")
            )
            client_timezone = request.POST.get("client_timezone")
            logger.info(
                "solver.pdf.begin solution_length=%s branch=%s elapsed_seconds=%s "
                "timezone=%s",
                len(solution),
                branch or "unspecified",
                elapsed_seconds,
                client_timezone or "server-default",
            )
            try:
                pdf_bytes = await asyncio.to_thread(
                    _render_document,
                    DocumentSource(
                        content=solution,
                        kind="solver",
                        fallback_title="Step-by-Step Mathematical Solution",
                        model=role_model("solver"),
                        elapsed_seconds=elapsed_seconds,
                        branch=branch,
                        techniques=techniques,
                        started_at=requested_started_at,
                        finished_at=finished_at,
                        display_timezone=client_timezone,
                        extract_answers=False,
                        problem=problem,
                    ),
                )
            except (RuntimeError, ValueError) as exc:
                logger.warning(
                    "solver.pdf.failed code=%s message=%s",
                    _classify_pdf_failure(exc).code,
                    exc,
                )
                return _pdf_failure_response(exc, filename)
            logger.info("solver.pdf.complete output_size_bytes=%s", len(pdf_bytes))
            token = await asyncio.to_thread(stash_pdf, pdf_bytes, filename)
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = content_disposition(filename)
            response["X-MathLLM-Filename"] = filename
            response["X-MathLLM-View-URL"] = reverse(
                "pdf_preview",
                args=(token, filename),
            )
            return response

        logger.warning("solver.request.rejected action=%s reason=unsupported", action)
        return JsonResponse({"error": "Unsupported solver action."}, status=400)
    except Exception:
        # Keep the client response generic while retaining details in server logs.
        logger.exception("Failed to process solver request")
        return JsonResponse(
            {"error": "The solver could not process your request. Please try again."},
            status=500,
        )


async def solver_guidance(request):
    """Queue a live guidance comment for an active solver run."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    run_id = (request.POST.get("run_id") or "").strip()
    comment = (
        request.POST.get("comment")
        or request.POST.get("guidance")
        or request.POST.get("message")
        or ""
    )
    comment = " ".join(comment.split())
    if not run_id:
        return JsonResponse(
            {"error": "A run id is required.", "code": "missing_run_id"},
            status=400,
        )
    if not comment:
        return JsonResponse(
            {"error": "Enter a guidance comment first.", "code": "empty_guidance"},
            status=400,
        )
    if len(comment) > MAX_FEEDBACK_LENGTH:
        return JsonResponse(
            {
                "error": (
                    f"Keep guidance under {MAX_FEEDBACK_LENGTH} characters."
                ),
                "code": "guidance_too_long",
            },
            status=400,
        )

    controller = get_run(run_id)
    if controller is None or controller.is_closed():
        return JsonResponse(
            {
                "error": "This solve is no longer active. Start a new solve to send guidance.",
                "code": "run_not_found",
            },
            status=404,
        )
    if not controller.submit(comment):
        return JsonResponse(
            {
                "error": "Guidance is already waiting to be applied. Wait a moment and try again.",
                "code": "guidance_queue_full",
            },
            status=429,
        )
    logger.info(
        "solver.guidance.queued run_id=%s pending=%s",
        run_id,
        controller.pending_count(),
    )
    return JsonResponse(
        {
            "ok": True,
            "accepted": True,
            "run_id": run_id,
            "pending": controller.pending_count(),
        }
    )


async def generator_pdf(request):
    """Render the streamed problem set as a downloadable PDF."""
    if request.method != "POST":
        logger.warning("generator.pdf.rejected method=%s", request.method)
        return HttpResponseNotAllowed(["POST"])

    requested_started_at = _parse_started_at(
        request.POST.get("started_at")
    )
    finished_at = timezone.now()
    created_at = requested_started_at or finished_at
    filename = build_document_filename(
        _generator_pdf_metadata(request.POST, created_at)
    )

    problems, pdf_error = _export_content(
        request.POST,
        "problems",
        kind="generator",
        filename=filename,
    )
    if pdf_error is not None:
        logger.warning("generator.pdf_rejected reason=incomplete_generation")
        return pdf_error
    assert problems is not None
    if not problems:
        logger.warning("generator.pdf_rejected reason=empty_problems")
        return _pdf_error_response(
            "EMPTY_OUTPUT",
            "No generated problems were provided to render.",
            filename,
            status=400,
            retryable=True,
        )
    if len(problems) > MAX_PDF_CONTENT_CHARS:
        logger.warning(
            "generator.pdf_rejected reason=content_too_large length=%s",
            len(problems),
        )
        return _pdf_error_response(
            "CONTENT_TOO_LARGE",
            "The generated problem set is too large to render as a PDF.",
            filename,
            status=400,
        )

    elapsed_seconds = _workflow_elapsed_seconds(request.POST.get("started_at"))
    client_timezone = request.POST.get("client_timezone")
    include_solutions = _generator_include_solutions(request.POST)
    logger.info(
        "generator.pdf.begin problem_length=%s elapsed_seconds=%s timezone=%s",
        len(problems),
        elapsed_seconds,
        client_timezone or "server-default",
    )
    try:
        pdf_bytes = await asyncio.to_thread(
            _render_document,
            DocumentSource(
                content=problems,
                kind="generator",
                fallback_title="Generated Mathematics Problem Set",
                model=role_model("generator"),
                elapsed_seconds=elapsed_seconds,
                started_at=requested_started_at,
                finished_at=finished_at,
                display_timezone=client_timezone,
                include_solutions=include_solutions,
            ),
        )
    except (RuntimeError, ValueError) as exc:
        logger.warning(
            "generator.pdf.failed code=%s message=%s",
            _classify_pdf_failure(exc).code,
            exc,
        )
        return _pdf_failure_response(exc, filename)

    logger.info("generator.pdf.complete output_size_bytes=%s", len(pdf_bytes))
    token = await asyncio.to_thread(stash_pdf, pdf_bytes, filename)
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition(filename)
    response["X-MathLLM-Filename"] = filename
    response["X-MathLLM-View-URL"] = reverse(
        "pdf_preview",
        args=(token, filename),
    )
    return response


@xframe_options_sameorigin
def pdf_preview(request, token: str, filename: str):
    """Serve a short-lived compiled PDF under its planned filename.

    The embedded browser viewer saves files under the last URL path segment, so
    ending this route with the descriptive filename prevents random blob UUID
    names from appearing in downloads.
    """
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])

    path = load_pdf(token, filename)
    if path is None:
        raise Http404("This PDF preview has expired or does not exist.")

    response = FileResponse(
        path.open("rb"),
        content_type="application/pdf",
        as_attachment=False,
        filename=filename,
    )
    response["Cache-Control"] = "private, max-age=3600"
    response["X-MathLLM-Filename"] = filename
    return response