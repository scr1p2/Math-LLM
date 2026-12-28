"""Image transcription, math solving, and LaTeX-to-PDF helpers for the solver."""

import asyncio
import base64
import io
import json
import logging
import re
import time
from threading import Event
from typing import Any, Iterator

import httpx
from django.conf import settings
from PIL import Image, ImageOps

from utility_scripts.curriculum import ALL_TECHNIQUES, MATH_BRANCHES
from utility_scripts.events import FeatureEvent
from utility_scripts.latex_contract import LATEX_CONTRACT_PROMPT
from utility_scripts.llm.generation import GenerationRun
from utility_scripts.llm.roles import options_with_deep_reasoning, role_config, role_model
from utility_scripts.llm.technique_trace import (
    TechniqueMarkerParser,
    derive_techniques_used,
)
from utility_scripts.llm.types import GenerationError
from utility_scripts.ollama import (
    chat_once,
    create_client,
    explain_ollama_error,
    stream_ollama_text,
)
from utility_scripts.pdf import (
    PDFLATEX_TIMEOUT_SECONDS,
    _compile_pdf,
    _escape_latex_text_specials,
    generate_pdf_bytes,
)
from utility_scripts.prompts.repository import append_completion_marker, load_prompt
from utility_scripts.problem_text import strip_code_fences

logger = logging.getLogger(__name__)

# Kept as module compatibility shims for callers and tests. Runtime code uses
# role_config() so models can be changed without importing new constants.
VISION_MODEL = settings.OLLAMA_VISION_MODEL
TEXT_MODEL = settings.OLLAMA_TEXT_MODEL
MAX_IMAGE_BYTES = 2_000_000
MAX_IMAGE_DIMENSION = 2048
MIN_IMAGE_QUALITY = 40


def read_prompt() -> str:
    """Read the solver's reusable instructions with file-change invalidation."""
    return load_prompt("solver")


def read_validation_prompt() -> str:
    """Read the strict math-problem classifier instructions."""
    return load_prompt("validate_problem")


_PLACEHOLDER_REASONS = {
    "<one short sentence>",
    "<brief user-facing reason>",
    "one short sentence",
    "brief user-facing reason",
    "short reason",
    "concise reason",
    "reason",
    "the text asks to solve an equation.",
}


def _normalize_rejection_reason(reason: str) -> str:
    """Discard placeholder or empty model reasons so the UI stays useful."""
    normalized = " ".join(reason.split()).strip()
    if not normalized:
        return ""
    if normalized.lower() in _PLACEHOLDER_REASONS:
        return ""
    if re.fullmatch(r"<[^<>]*>", normalized):
        return ""
    return normalized


def parse_validation_verdict(raw_response: str) -> tuple[bool, str] | None:
    """Parse the classifier's JSON verdict, tolerating fenced output.

    Returns ``None`` when the response is missing, malformed, or does not
    contain a boolean ``is_math_problem`` field. Callers treat ``None`` as a
    validation failure rather than silently accepting the problem.
    """
    if not raw_response or not raw_response.strip():
        return None

    cleaned = re.sub(
        r"```(?:json)?\s*|\s*```",
        "",
        raw_response,
        flags=re.IGNORECASE,
    ).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        return None

    try:
        payload = json.loads(cleaned[start:end + 1])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None

    verdict = payload.get("is_math_problem")
    if not isinstance(verdict, bool):
        return None

    raw_reason = payload.get("reason")
    reason = (
        _normalize_rejection_reason(raw_reason)
        if isinstance(raw_reason, str)
        else ""
    )
    if not verdict and not reason:
        reason = (
            "This does not appear to be a math problem. "
            "Please enter a math problem and try again."
        )
    return verdict, reason


class ValidationTimeoutError(RuntimeError):
    """Raised when the validator model exceeds its configured read timeout."""


def validate_math_problem(problem_text: str) -> tuple[bool, str]:
    """Ask the configured validator model whether the text is a math problem.

    Raises ``RuntimeError`` when the model is unreachable or returns an
    unusable verdict so the caller can surface a retryable error. A well-formed
    negative verdict is returned as ``(False, reason)``.
    """
    validator = role_config("validator")
    model = validator.model
    options = validator.options
    validator_timeout = getattr(settings, "OLLAMA_VALIDATOR_TIMEOUT_SECONDS", 0)
    timeout_label = (
        f"{validator_timeout:g}s"
        if isinstance(validator_timeout, (int, float)) and validator_timeout > 0
        else "unlimited"
    )
    started_at = time.monotonic()
    logger.info(
        "solver.validation.begin model=%s timeout=%s",
        model,
        timeout_label,
    )
    message = (
        f"{read_validation_prompt()}\n\n"
        "<<<PROBLEM\n"
        f"{problem_text}\n"
        "PROBLEM>>>"
    )

    try:
        with create_client(read_timeout=validator_timeout) as validator_client:
            raw_response = chat_once(
                model=model,
                messages=[{"role": "user", "content": message}],
                options=options,
                think=False,
                format="json",
                client=validator_client,
            )
    except httpx.TimeoutException as exc:
        elapsed = time.monotonic() - started_at
        logger.warning(
            "solver.validation.timeout model=%s timeout=%s elapsed_seconds=%.2f",
            model,
            timeout_label,
            elapsed,
        )
        if isinstance(validator_timeout, (int, float)) and validator_timeout > 0:
            detail = (
                f"The validator model '{model}' did not respond within "
                f"{validator_timeout:g} seconds. It may still be loading the "
                "model or processing the problem. Set OLLAMA_VALIDATOR_MODEL "
                "to a faster non-reasoning model, raise "
                "OLLAMA_VALIDATOR_TIMEOUT_SECONDS, or set it to 0 for no timeout."
            )
        else:
            detail = (
                f"The validator model '{model}' did not respond. It may still "
                "be loading the model or processing the problem. Please try again."
            )
        raise ValidationTimeoutError(detail) from exc
    except Exception as exc:
        logger.exception(
            "solver.validation.failed model=%s elapsed_seconds=%.2f",
            model,
            time.monotonic() - started_at,
        )
        raise RuntimeError(explain_ollama_error(exc, model)) from exc

    verdict = parse_validation_verdict(raw_response)
    if verdict is None:
        logger.warning(
            "solver.validation.unparseable model=%s response_length=%s "
            "elapsed_seconds=%.2f",
            model,
            len(raw_response or ""),
            time.monotonic() - started_at,
        )
        raise RuntimeError(
            "We could not verify that this is a math problem. Please try again."
        )

    logger.info(
        "solver.validation.complete model=%s is_math_problem=%s "
        "elapsed_seconds=%.2f",
        model,
        verdict[0],
        time.monotonic() - started_at,
    )
    return verdict


def ensure_image_bytes(image: Any) -> bytes:
    """Normalize supported image inputs to bytes for the vision model.

    Accepts raw bytes, bytearrays, readable upload/file objects, and file paths.
    Unsupported values fail explicitly rather than being sent to the model in
    an ambiguous format.
    """
    if image is None:
        raise ValueError("image cannot be None")

    if isinstance(image, (bytes, bytearray)):
        return bytes(image)

    if hasattr(image, "read"):
        data = image.read()
        if hasattr(image, "seek"):
            try:
                image.seek(0)
            except (AttributeError, OSError):
                pass
        return bytes(data) if isinstance(data, (bytes, bytearray)) else data

    if isinstance(image, str):
        with open(image, "rb") as image_file:
            return image_file.read()

    raise TypeError(f"Unsupported image type: {type(image)!r}")


def _resize_image_bytes(image_bytes: bytes, max_bytes: int = MAX_IMAGE_BYTES) -> bytes:
    """Shrink an uploaded image until it fits Ollama's payload limits.

    Large math scans can be several MB in size, which causes some local Ollama
    installations to reject the request with a 400/"entity too large" response.
    The image is converted to JPEG and progressively downscaled until the payload
    is safely under the configured byte limit.
    """
    if len(image_bytes) <= max_bytes:
        return image_bytes

    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode not in {"RGB", "L"}:
                image = image.convert("RGB")

            for quality in range(90, MIN_IMAGE_QUALITY - 1, -10):
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality, optimize=True)
                encoded = buffer.getvalue()
                if len(encoded) <= max_bytes:
                    return encoded

                if image.width > MAX_IMAGE_DIMENSION or image.height > MAX_IMAGE_DIMENSION:
                    scale = MAX_IMAGE_DIMENSION / max(image.width, image.height)
                    resized = image.resize(
                        (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                        Image.Resampling.LANCZOS,
                    )
                    image = resized
                    buffer = io.BytesIO()
                    image.save(buffer, format="JPEG", quality=quality, optimize=True)
                    encoded = buffer.getvalue()
                    if len(encoded) <= max_bytes:
                        return encoded

            buffer = io.BytesIO()
            image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
            image.save(buffer, format="JPEG", quality=MIN_IMAGE_QUALITY, optimize=True)
            encoded = buffer.getvalue()
            if len(encoded) <= max_bytes:
                return encoded

    except Exception:
        logger.exception("solver.image.resize_failed input_size_bytes=%s", len(image_bytes))
        pass

    raise ValueError(
        "The uploaded image is too large to send to the vision model. "
        "Please upload a smaller or lower-resolution image."
    )


def _image_to_ollama_payload(image: Any) -> str:
    """Prepare the image payload for Ollama while keeping file size in check.

    The backend compresses large scans before sending them to the model because a
    raw image payload can trigger 400 responses from local Ollama instances even
    when the request itself is otherwise valid.
    """
    original_bytes = ensure_image_bytes(image)
    image_bytes = _resize_image_bytes(original_bytes)
    logger.info(
        "solver.image.payload.prepared original_size_bytes=%s model_payload_size_bytes=%s",
        len(original_bytes),
        len(image_bytes),
    )
    return base64.b64encode(image_bytes).decode("utf-8")


def process_image_events(
    image: Any,
    *,
    cancellation_event: Event | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield status and transcription events for an uploaded math problem."""
    logger.info("solver.image.pipeline.begin")
    yield ("status", "Preparing the uploaded image for the vision model...")
    if cancellation_event is not None and cancellation_event.is_set():
        logger.info("solver.image.pipeline.cancelled stage=preparation")
        return
    img_b64 = _image_to_ollama_payload(image)

    if cancellation_event is not None and cancellation_event.is_set():
        logger.info("solver.image.pipeline.cancelled stage=model_start")
        return
    vision = role_config("vision")
    yield ("status", f"Transcribing with {vision.model}...")
    try:
        started_at = time.monotonic()
        logger.info("solver.image.model.begin model=%s", vision.model)
        chunk_count = 0
        run = GenerationRun(
            "vision",
            [{
                "role": "user",
                "content": (
                    "Transcribe this math problem exactly, using LaTeX for all "
                    "notation. Return only the transcribed problem text. Do not "
                    "wrap it in Markdown, code fences, or a code block."
                ),
                "images": [img_b64],
            }],
            cancellation_event=cancellation_event,
            max_attempts=1,
        )
        content_parts: list[str] = []
        for event in run.events():
            if event.type == "content":
                chunk_count += 1
                content_parts.append(event.text)
                yield ("content", event.text)
            elif event.type == "replace":
                replacement = (getattr(event, "payload", None) or {}).get("text", "")
                content_parts = [replacement]
                yield ("replace", replacement)
            elif event.type == "done":
                raw_text = "".join(content_parts)
                cleaned_text = strip_code_fences(raw_text)
                if cleaned_text != raw_text:
                    yield ("replace", cleaned_text)
                yield event
            elif event.type in {"status", "warning"} and event.text:
                yield ("status", event.text)
        if cancellation_event is not None and cancellation_event.is_set():
            logger.info("solver.image.model.cancelled model=%s", vision.model)
        else:
            logger.info(
                "solver.image.model.complete model=%s chunks=%s elapsed_seconds=%.2f",
                vision.model,
                chunk_count,
                time.monotonic() - started_at,
            )
    except Exception as exc:
        logger.exception("solver.image.model.failed model=%s", vision.model)
        message = str(exc).lower()
        if "too large" in message or "entity too large" in message or "payload too large" in message:
            raise RuntimeError(
                "The uploaded image is too large for the Ollama model. "
                "Please upload a smaller image or a lower-resolution scan."
            ) from exc
        if isinstance(exc, GenerationError):
            raise RuntimeError(str(exc)) from exc
        raise RuntimeError(explain_ollama_error(exc, vision.model)) from exc


def process_image(
    image: Any,
    *,
    cancellation_event: Event | None = None,
) -> Iterator[str]:
    """Stream one vision-model transcription of an uploaded math problem."""
    for event in process_image_events(
        image,
        cancellation_event=cancellation_event,
    ):
        if isinstance(event, FeatureEvent):
            if event.type == "content":
                yield event.text
        elif event[0] == "content":
            yield event[1]


def build_solver_prompt(
    problem_text: str,
    *,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
) -> str:
    """Combine the problem, the student's selections, and solver instructions."""
    context_lines = []
    if branch:
        context_lines.append(
            f"The student classified this problem under the branch of mathematics: {branch}."
        )
    if techniques:
        context_lines.append(
            "The student suggests these solving techniques as guidance: "
            + ", ".join(techniques)
            + "."
        )
    if additional_technique:
        context_lines.append(
            "Additional guidance from the student: " + additional_technique
        )
    if techniques or additional_technique:
        context_lines.append(
            "These suggestions are optional. Use them where they genuinely help; "
            "if a different method is clearly more appropriate, use it and briefly "
            "explain why."
        )
    elif branch:
        context_lines.append(
            "No techniques were preselected; choose the most appropriate method(s)."
        )

    parts = [
        "Give a clear, step-by-step mathematical derivation with concise "
        "justifications and explain the concepts used. Show the user-facing "
        "solution, not private internal thoughts. Write in LaTeX and return "
        "only the content that belongs inside a LaTeX document body; do not "
        "include a document class, package imports, document environment, or "
        "Markdown code fences.",
        problem_text,
    ]
    if context_lines:
        parts.append("Student context:\n" + "\n".join(context_lines))
    if branch and MATH_BRANCHES.get(branch):
        parts.append(
            "Canonical technique names for this branch: "
            + ", ".join(MATH_BRANCHES[branch])
            + "."
        )
    parts.append("Here are the instructions I want you to follow:\n\n" + read_prompt())
    parts.append(LATEX_CONTRACT_PROMPT)
    return append_completion_marker("\n\n".join(parts))


def _solver_messages(
    problem_text: str,
    *,
    branch: str | None,
    techniques: tuple[str, ...],
    additional_technique: str,
) -> list[dict[str, Any]]:
    return [{
        "role": "user",
        "content": build_solver_prompt(
            problem_text,
            branch=branch,
            techniques=techniques,
            additional_technique=additional_technique,
        ),
    }]


def solve(
    problem_text: str,
    *,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
    cancellation_event: Event | None = None,
) -> Iterator[str]:
    """Yield one completed, validated LaTeX solution from the text model.

    This compatibility wrapper is used by the direct-to-PDF path.  Interactive
    solver requests use :func:`solve_events`, which forwards progress and
    completion metadata to the browser.
    """
    if cancellation_event is not None and cancellation_event.is_set():
        logger.info("solver.text.pipeline.cancelled stage=before_model_request")
        return

    started_at = time.monotonic()
    solver = role_config("solver")
    logger.info(
        "solver.text.model.begin model=%s problem_length=%s",
        solver.model,
        len(problem_text),
    )
    try:
        run = GenerationRun(
            "solver",
            _solver_messages(
                problem_text,
                branch=branch,
                techniques=techniques,
                additional_technique=additional_technique,
            ),
            cancellation_event=cancellation_event,
        )
        for event in run.events():
            if event.type == "content":
                yield event.text
    except GenerationError:
        raise
    except Exception as exc:
        logger.exception("solver.text.model.failed model=%s", solver.model)
        raise RuntimeError(explain_ollama_error(exc, solver.model)) from exc

    if cancellation_event is not None and cancellation_event.is_set():
        logger.info("solver.text.model.cancelled model=%s", solver.model)
        return
    logger.info(
        "solver.text.model.complete model=%s chars=%s elapsed_seconds=%.2f",
        solver.model,
        run.result.content_chars,
        time.monotonic() - started_at,
    )


def solve_complete(
    problem_text: str,
    *,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
    cancellation_event: Event | None = None,
) -> str:
    """Return one complete, validated solution without exposing partial text.

    The direct-to-PDF path uses this so a retry can replace a truncated attempt
    instead of concatenating both attempts.
    """
    if cancellation_event is not None and cancellation_event.is_set():
        logger.info("solver.text.pipeline.cancelled stage=before_model_request")
        return ""
    solver = role_config("solver")
    run = GenerationRun(
        "solver",
        _solver_messages(
            problem_text,
            branch=branch,
            techniques=techniques,
            additional_technique=additional_technique,
        ),
        cancellation_event=cancellation_event,
        store_result=False,
    )
    result = run.run()
    if not result.complete:
        raise GenerationError(
            "incomplete_generation",
            "The model stopped before finishing the solution.",
        )
    return result.content


def _stream_solver_run(
    run: GenerationRun,
    *,
    problem_text: str,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
) -> Iterator[Any]:
    """Translate generation events into reasoning, content, and technique events."""
    reasoning_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
    content_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
    saw_reasoning = False
    saw_model_technique = False

    def parser_events(
        pieces: list[tuple[str, object]],
        *,
        channel: str,
    ) -> Iterator[FeatureEvent]:
        nonlocal saw_model_technique
        for kind, value in pieces:
            if kind == "text" and isinstance(value, str) and value:
                yield FeatureEvent(channel, text=value)
            elif kind == "technique":
                saw_model_technique = True
                yield FeatureEvent(
                    "technique",
                    payload=value.as_payload(source="model"),
                )

    for event in run.events():
        if event.type == "reasoning":
            saw_reasoning = True
            yield from parser_events(
                reasoning_parser.feed(event.text),
                channel="reasoning",
            )
            continue
        if event.type == "content":
            for kind, value in content_parser.feed(event.text):
                if kind == "text" and isinstance(value, str) and value:
                    yield FeatureEvent("content", text=value)
            continue
        if event.type == "replace":
            channel = (event.payload or {}).get("channel", "content")
            if channel == "reasoning":
                reasoning_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
            else:
                content_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
            yield event
            continue
        if event.type == "reset":
            channel = (event.payload or {}).get("channel", "content")
            if channel == "reasoning":
                reasoning_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
                saw_reasoning = False
                saw_model_technique = False
            else:
                content_parser = TechniqueMarkerParser(ALL_TECHNIQUES)
            yield event
            continue
        if event.type == "done":
            for kind, value in content_parser.flush():
                if kind == "text" and isinstance(value, str) and value:
                    yield FeatureEvent("content", text=value)
            yield from parser_events(
                reasoning_parser.flush(),
                channel="reasoning",
            )
            if not saw_reasoning and not saw_model_technique:
                for name in derive_techniques_used(
                    getattr(run.result, "content", ""),
                    ALL_TECHNIQUES,
                ):
                    yield FeatureEvent(
                        "technique",
                        payload={
                            "name": name,
                            "state": "worked",
                            "source": "derived",
                        },
                    )
            yield event
            return
        yield event


def solve_events(
    problem_text: str,
    *,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
    source: str = "image",
    cancellation_event: Event | None = None,
    run_controller: Any = None,
    resume_content: str = "",
    resume_reasoning: str = "",
    skip_validation: bool = False,
    deep_reasoning: bool = False,
) -> Iterator[Any]:
    """Validate the problem, then stream the solution as model events.

    A well-formed negative verdict is emitted as an ``invalid`` event so the
    browser can restore the form with the classifier's reason. Model or
    parsing failures are emitted as ``error`` events because they are
    retryable rather than a property of the user's input.
    """
    yield ("status", "Checking that this is a math problem...")
    if cancellation_event is not None and cancellation_event.is_set():
        return

    if skip_validation and resume_content:
        yield ("status", "Resuming from the saved checkpoint...")
    else:
        try:
            is_math_problem, reason = validate_math_problem(problem_text)
        except ValidationTimeoutError as exc:
            yield FeatureEvent(
                "error",
                text=str(exc),
                payload={
                    "code": "validation_timeout",
                    "error": str(exc),
                    "retryable": True,
                },
            )
            return
        except RuntimeError as exc:
            yield ("error", str(exc))
            return

        if not is_math_problem:
            logger.info(
                "solver.validation.rejected source=%s problem_length=%s",
                source,
                len(problem_text),
            )
            yield ("invalid", reason)
            return

    solver = role_config("solver")
    options = options_with_deep_reasoning(solver, deep_reasoning)
    yield ("status", "Math problem verified.")
    yield ("status", f"Starting {solver.model}...")
    if cancellation_event is not None and cancellation_event.is_set():
        return

    if run_controller is not None and cancellation_event is None:
        cancellation_event = run_controller.cancellation_event
    run = GenerationRun(
        "solver",
        _solver_messages(
            problem_text,
            branch=branch,
            techniques=techniques,
            additional_technique=additional_technique,
        ),
        cancellation_event=cancellation_event,
        controller=run_controller,
        options=options,
        resume_content=resume_content,
        resume_reasoning=resume_reasoning,
    )
    try:
        yield from _stream_solver_run(
            run,
            problem_text=problem_text,
            branch=branch,
            techniques=techniques,
            additional_technique=additional_technique,
        )
    except GenerationError as exc:
        logger.warning(
            "solver.generation.failed code=%s retryable=%s message=%s",
            exc.code,
            exc.retryable,
            exc,
        )
        yield FeatureEvent(
            "error",
            text=str(exc),
            payload={
                "code": exc.code,
                "error": str(exc),
                "retryable": exc.retryable,
            },
        )


async def solve_problem_to_pdf(
    problem_text: str,
    *,
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    additional_technique: str = "",
) -> bytes:
    """Run the solve-then-render pipeline without blocking the event loop.

    Both model inference and subprocess-based PDF compilation are synchronous
    operations, so each is moved to a worker thread before awaiting its result.
    """
    logger.info("solver.solve_to_pdf.begin problem_length=%s", len(problem_text))
    solution = await asyncio.to_thread(
        solve_complete,
        problem_text,
        branch=branch,
        techniques=techniques,
        additional_technique=additional_technique,
    )
    pdf_bytes = await asyncio.to_thread(
        generate_pdf_bytes,
        solution,
        model=role_model("solver"),
        branch=branch,
        techniques=techniques,
        extract_answers=False,
    )
    logger.info("solver.solve_to_pdf.complete output_size_bytes=%s", len(pdf_bytes))
    return pdf_bytes
