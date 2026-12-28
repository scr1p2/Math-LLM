"""Problem-generation prompt building and streaming events."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from threading import Event
from typing import Any, Iterator

from utility_scripts.curriculum import PROBLEM_STYLES
from utility_scripts.events import FeatureEvent
from utility_scripts.generation_cleanup import normalize_problem_set
from utility_scripts.generation_store import stash_generation
from utility_scripts.latex_contract import LATEX_CONTRACT_PROMPT
from utility_scripts.llm.generation import GenerationRun
from utility_scripts.llm.roles import options_with_deep_reasoning, role_config
from utility_scripts.llm.types import GenerationError
from utility_scripts.prompts.repository import (
    append_completion_marker,
    ensure_placeholders,
    load_prompt,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GeneratorRequest:
    concepts: tuple[str, ...]
    style: str
    difficulty: str
    count: int
    include_solutions: bool
    deep_reasoning: bool = False


def read_generator_prompt() -> str:
    """Read the reusable generator instructions with change invalidation."""
    return load_prompt("generator")


def parse_generator_request(post) -> GeneratorRequest:
    """Validate submitted generator options.

    Validation lives in :class:`mainapp.forms.GeneratorForm` so the HTML form
    and the streaming endpoint share a single source of truth. Raises
    ``ValueError`` with a user-facing message for invalid input.
    """
    # Imported lazily to keep utility modules usable without importing the app
    # until validation is actually requested.
    from mainapp.forms import GeneratorForm, first_form_error

    form = GeneratorForm(post)
    if not form.is_valid():
        raise ValueError(first_form_error(form))

    data = form.cleaned_data
    return GeneratorRequest(
        concepts=tuple(data["concepts"]),
        style=data["style"],
        difficulty=data["difficulty"],
        count=data["count"],
        include_solutions=data["include_solutions"],
        deep_reasoning=data.get("deep_reasoning", False),
    )


def build_generator_prompt(
    request: GeneratorRequest,
    *,
    start_number: int = 1,
) -> str:
    """Combine the reusable prompt with the user's selections."""
    end_number = start_number + request.count - 1
    replacements = {
        "{{count}}": str(request.count),
        "{{concepts}}": ", ".join(request.concepts),
        "{{style}}": PROBLEM_STYLES[request.style],
        "{{difficulty}}": request.difficulty,
        "{{include_solutions}}": "yes" if request.include_solutions else "no",
        "{{start_number}}": str(start_number),
        "{{end_number}}": str(end_number),
    }

    prompt = read_generator_prompt()
    ensure_placeholders(prompt, tuple(replacements))
    for token, value in replacements.items():
        prompt = prompt.replace(token, value)
    return append_completion_marker(prompt + "\n\n" + LATEX_CONTRACT_PROMPT)


def _batch_request(request: GeneratorRequest, count: int) -> GeneratorRequest:
    return GeneratorRequest(
        concepts=request.concepts,
        style=request.style,
        difficulty=request.difficulty,
        count=count,
        include_solutions=request.include_solutions,
        deep_reasoning=request.deep_reasoning,
    )


def generate_events(
    request: GeneratorRequest,
    *,
    cancellation_event: Event | None = None,
    existing_parts: list[str] | None = None,
    start_batch: int = 0,
) -> Iterator[Any]:
    """Yield status and content events for a generated problem set."""
    generator = role_config("generator")
    options = options_with_deep_reasoning(generator, request.deep_reasoning)
    yield ("status", f"Starting {generator.model}...")
    if cancellation_event is not None and cancellation_event.is_set():
        return

    batch_size = max(1, generator.batch_size)
    logger.info(
        "generator.model.begin model=%s style=%s difficulty=%s count=%s "
        "concepts=%s batch_size=%s",
        generator.model,
        request.style,
        request.difficulty,
        request.count,
        len(request.concepts),
        batch_size,
    )

    parts: list[str] = list(existing_parts or [])
    warnings: list[str] = []
    attempts_total = 0
    usage_totals = {
        "eval_count": 0,
        "prompt_eval_count": 0,
        "eval_duration_ns": 0,
        "prompt_eval_duration_ns": 0,
    }

    if request.count > 1:
        yield FeatureEvent(
            "progress",
            payload={
                "stage": "generate",
                "completed": 0,
                "total": request.count,
            },
        )

    start_offset = start_batch * batch_size
    for offset in range(start_offset, request.count, batch_size):
        if cancellation_event is not None and cancellation_event.is_set():
            return
        batch_count = min(batch_size, request.count - offset)
        start_number = offset + 1
        end_number = offset + batch_count
        batch = _batch_request(request, batch_count)
        prompt = build_generator_prompt(batch, start_number=start_number)
        if request.count > batch_size:
            yield (
                "status",
                f"Generating problems {start_number}-{end_number} of {request.count}...",
            )

        previous_content = "\n\n".join(part for part in parts if part.strip())
        run = GenerationRun(
            "generator",
            [{"role": "user", "content": prompt}],
            cancellation_event=cancellation_event,
            options=options,
            store_result=False,
        )
        try:
            for event in run.events():
                if event.type in {"done", "replace"}:
                    # Per-batch replacements and completion events are internal;
                    # the combined problem set is rendered below.
                    continue
                if event.type == "reset":
                    # A retry inside one batch must not erase earlier batches.
                    yield FeatureEvent(
                        "replace",
                        payload={"channel": "content", "text": previous_content},
                    )
                    continue
                yield event
        except GenerationError as exc:
            logger.warning(
                "generator.generation.failed code=%s retryable=%s message=%s",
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
            return

        if cancellation_event is not None and cancellation_event.is_set():
            return

        batch_result = run.result
        batch_content = batch_result.content.strip()
        if not batch_content:
            yield FeatureEvent(
                "error",
                text="The model returned an empty problem set.",
                payload={"code": "empty_output", "retryable": True},
            )
            return
        parts.append(batch_content)
        warnings.extend(batch_result.warnings)
        attempts_total += batch_result.attempts
        usage = batch_result.usage
        usage_totals["eval_count"] += usage.eval_count
        usage_totals["prompt_eval_count"] += usage.prompt_eval_count
        usage_totals["eval_duration_ns"] += usage.eval_duration_ns
        usage_totals["prompt_eval_duration_ns"] += usage.prompt_eval_duration_ns
        if request.count > batch_size:
            yield (
                "status",
                f"Finished problems {start_number}-{end_number} of {request.count}.",
            )
        yield FeatureEvent(
            "progress",
            payload={
                "stage": "generate",
                "completed": end_number,
                "total": request.count,
            },
        )
        yield FeatureEvent(
            "batch_complete",
            payload={
                "index": len(parts) - 1,
                "text": batch_content,
                "completed": end_number,
                "total": request.count,
            },
        )

    if request.count > 1:
        yield ("status", "Assembling the problem set...")
        yield FeatureEvent(
            "progress",
            payload={
                "stage": "assemble",
                "completed": request.count,
                "total": request.count,
            },
        )

    combined = "\n\n".join(part for part in parts if part.strip()).strip()
    if not combined:
        yield FeatureEvent(
            "error",
            text="The model returned an empty problem set.",
            payload={"code": "empty_output", "retryable": True},
        )
        return

    combined = normalize_problem_set(
        combined,
        include_solutions=request.include_solutions,
    )
    if not combined:
        yield FeatureEvent(
            "error",
            text="The model returned no usable problems after cleanup.",
            payload={"code": "empty_output", "retryable": True},
        )
        return

    token = stash_generation(
        combined,
        kind="generator",
        complete=True,
        finish_reason="stop",
        warnings=warnings,
    )
    yield FeatureEvent(
        "replace",
        payload={"channel": "content", "text": combined},
    )
    yield FeatureEvent(
        "done",
        payload={
            "complete": True,
            "reason": "stop",
            "usage": usage_totals,
            "chars": len(combined),
            "attempts": attempts_total or 1,
            "warnings": warnings,
            "result_token": token,
        },
    )
    logger.info(
        "generator.model.complete model=%s chars=%s batches=%s",
        generator.model,
        len(combined),
        len(parts),
    )
