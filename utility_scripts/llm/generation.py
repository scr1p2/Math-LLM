"""Role-based generation with continuation, steering, and bounded retries."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import asdict
from threading import Event
from typing import Any

from django.conf import settings

from utility_scripts.events import FeatureEvent
from utility_scripts.generation_cleanup import strip_model_commentary
from utility_scripts.generation_store import stash_generation
from utility_scripts.llm.providers.base import ChatRequest
from utility_scripts.llm.roles import RoleConfig, get_provider, role_config
from utility_scripts.llm.technique_trace import strip_technique_markers
from utility_scripts.llm.types import (
    Completed,
    Failed,
    GenerationError,
    GenerationResult,
    ReasoningDelta,
    TextDelta,
    Usage,
)
from utility_scripts.latex_contract import normalize_latex, validate_latex
from utility_scripts.ollama import explain_ollama_error
from utility_scripts.prompts.repository import (
    END_MARKER,
    strip_completion_marker,
)

logger = logging.getLogger(__name__)

PROGRESS_INTERVAL_SECONDS = 0.8
MAX_GUIDANCE_UPDATES = 8


def _usage_payload(usage: Usage) -> dict[str, int]:
    return asdict(usage)


def _output_limit(options: dict[str, Any], role: RoleConfig) -> int | None:
    """Return the positive output cap, or None when generation is unlimited.

    Ollama treats a negative ``num_predict`` (normally -1) as unlimited. This
    app also treats 0 and any non-numeric value as unlimited so the UI never
    advertises a nonsensical budget such as "limit 0" or "limit -1".
    """
    value = options.get("num_predict", role.num_predict)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = int(value)
    return value if value > 0 else None


def _merge_usage(total: Usage, addition: Usage) -> Usage:
    return Usage(
        eval_count=total.eval_count + addition.eval_count,
        prompt_eval_count=total.prompt_eval_count + addition.prompt_eval_count,
        eval_duration_ns=total.eval_duration_ns + addition.eval_duration_ns,
        prompt_eval_duration_ns=(
            total.prompt_eval_duration_ns + addition.prompt_eval_duration_ns
        ),
    )


def _retry_options(options: dict[str, Any], multiplier: int) -> dict[str, Any]:
    updated = dict(options)
    current = updated.get("num_predict")
    if isinstance(current, (int, float)) and current > 0:
        updated["num_predict"] = int(current) * max(1, multiplier)
    return updated


class GenerationRun:
    """One generation request that can be consumed as UI events or as a result."""

    def __init__(
        self,
        role_name: str,
        messages: list[dict[str, Any]],
        *,
        cancellation_event: Event | None = None,
        controller: Any = None,
        options: dict[str, Any] | None = None,
        require_sentinel: bool | None = None,
        validate_latex_output: bool | None = None,
        store_result: bool | None = None,
        max_attempts: int | None = None,
        resume_content: str = "",
        resume_reasoning: str = "",
        resume_reason: str = "resume",
    ):
        self.role: RoleConfig = role_config(role_name)
        self.messages = messages
        self.controller = controller
        self.cancellation_event = cancellation_event
        if self.cancellation_event is None and controller is not None:
            self.cancellation_event = controller.cancellation_event
        self.options = dict(options if options is not None else self.role.options)
        self.require_sentinel = (
            self.role.require_sentinel if require_sentinel is None else require_sentinel
        )
        self.validate_latex_output = (
            self.role.validate_latex
            if validate_latex_output is None
            else validate_latex_output
        )
        self.store_result = (
            self.role.store_result if store_result is None else store_result
        )
        self.max_attempts = max(1, max_attempts or self.role.max_attempts)
        self.resume_content = resume_content
        self.resume_reasoning = resume_reasoning
        self.resume_reason = resume_reason
        self.result = GenerationResult()

    def _cancelled(self) -> bool:
        return bool(
            self.cancellation_event is not None
            and self.cancellation_event.is_set()
        )

    def _continuation_messages(
        self,
        *,
        content: str,
        reasoning: str,
        guidance: list[str],
        reason: str,
        prior_guidance: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Build a continuation prompt preserving earlier reasoning and draft."""
        base = [dict(message) for message in self.messages]
        draft, _ = strip_completion_marker(content or "")
        draft = strip_technique_markers(draft).strip()
        prior_reasoning = strip_technique_markers(reasoning or "").strip()

        is_guidance = bool(guidance) or reason == "guidance"
        is_resume = reason == "resume"
        if draft and not is_guidance:
            base.append({"role": "assistant", "content": draft})

        sections: list[str] = []
        if prior_guidance:
            earlier = "\n".join(f"- {item}" for item in prior_guidance)
            sections.append(
                "Guidance the user already gave for this solve (keep applying "
                f"it unless the new guidance replaces it):\n{earlier}"
            )
        if is_guidance:
            guidance_block = "\n".join(f"- {item}" for item in guidance)
            sections.append(
                "The user sent new guidance while you were solving:\n"
                f"{guidance_block}\n"
                "Apply this guidance to your solution. Restart the final "
                "LaTeX answer from the beginning and return the complete "
                "corrected solution. Keep any correct work already present "
                "in your draft, correct anything the guidance identifies as "
                "wrong, and follow the user's direction when it changes your "
                "approach."
            )
        else:
            if is_resume:
                sections.append(
                    "The user asked you to continue solving from a saved "
                    "checkpoint. Continue from exactly where the draft and "
                    "reasoning stopped. Do not restart from the beginning or "
                    "repeat text that is already in your draft."
                )
            else:
                sections.append(
                    "Your previous response stopped because it reached the current "
                    "output segment limit. Continue the solution from exactly where "
                    "you stopped. Do not restart from the beginning or repeat text "
                    "that is already in your draft."
                )

        if prior_reasoning:
            sections.append(
                "Your private reasoning so far (use it for continuity; do not "
                "repeat it verbatim in the final answer):\n"
                f"{prior_reasoning}"
            )
        if draft:
            if is_guidance:
                sections.append(
                    "Your draft so far (already written; use it as the starting "
                    "point for the corrected complete solution):\n"
                    f"{draft}"
                )
            else:
                sections.append(
                    "Your draft so far (already written; continue directly "
                    "after it):\n"
                    f"{draft}"
                )

        if is_guidance:
            sections.append(
                "Return the complete corrected LaTeX document body from the "
                "beginning. When the entire solution is complete, output this "
                f"exact final line and nothing after it:\n{END_MARKER}"
            )
        else:
            sections.append(
                "Return only the remaining LaTeX document body after your "
                "draft. When the entire solution is complete, output this exact "
                f"final line and nothing after it:\n{END_MARKER}"
            )
        base.append({"role": "user", "content": "\n\n".join(sections)})
        return base

    def events(self) -> Iterator[FeatureEvent]:
        """Yield UI events and update ``self.result`` until completion."""
        if self._cancelled():
            return

        started_at = time.monotonic()
        # Zero disables the overall deadline; a positive value caps one run.
        deadline_seconds = int(
            getattr(settings, "OLLAMA_GENERATION_DEADLINE_SECONDS", 0)
        )
        result = GenerationResult()
        self.result = result
        if self.resume_content:
            result.content = self.resume_content
            result.reasoning = self.resume_reasoning
            result.reasoning_chars = len(self.resume_reasoning)
            result.finish_reason = "unknown"
            result.complete = False
            result.sentinel_found = False
            messages = self._continuation_messages(
                content=self.resume_content,
                reasoning=self.resume_reasoning,
                guidance=[],
                reason=self.resume_reason,
                prior_guidance=[],
            )
            streamed_content = ""
            content_started = bool(self.resume_content)
            reasoning_started = bool(self.resume_reasoning)
        options = dict(self.options)
        messages = [dict(message) for message in self.messages]
        streamed_content = ""
        request_count = 0
        length_continuations = 0
        guidance_count = 0
        retry_count = 0
        reasoning_started = False
        content_started = False
        applied_guidance: list[str] = []
        last_error: GenerationError | None = None
        max_length_continuations = max(0, self.max_attempts - 1)

        while True:
            if self._cancelled():
                result.finish_reason = "cancelled"
                self.result = result
                return

            # Guidance that arrived before the next segment starts is folded
            # into the continuation prompt immediately.
            if self.controller is not None and self.controller.has_guidance():
                instructions = self.controller.take_guidance()
                if instructions:
                    guidance_count += 1
                    if guidance_count > MAX_GUIDANCE_UPDATES:
                        last_error = GenerationError(
                            "guidance_limit",
                            "Too many guidance updates were sent for one solve. "
                            "Please try again.",
                            retryable=False,
                        )
                        break
                    result.guidance_applied = guidance_count
                    yield FeatureEvent(
                        "guidance",
                        text="Applying your guidance and continuing...",
                        payload={"guidance": instructions},
                    )
                    messages = self._continuation_messages(
                        content=result.content,
                        reasoning=result.reasoning,
                        guidance=instructions,
                        reason="guidance",
                        prior_guidance=applied_guidance,
                    )
                    applied_guidance.extend(instructions)
                    result.content = ""
                    streamed_content = ""
                    content_started = False
                    result.provider_completed = False
                    result.finish_reason = "unknown"
                    result.sentinel_found = True
                    yield FeatureEvent(
                        "replace",
                        payload={"channel": "content", "text": ""},
                    )
                    continue

            request_count += 1
            result.attempts = request_count
            last_progress = 0.0
            attempt_started_at = time.monotonic()
            completed = False

            provider = get_provider(self.role.provider_name)
            request = ChatRequest(
                model=self.role.model,
                messages=messages,
                options=options,
                think=self.role.think,
                cancellation_event=self.cancellation_event,
            )
            iterator = provider.stream(request)
            try:
                for event in iterator:
                    if self._cancelled():
                        result.finish_reason = "cancelled"
                        self.result = result
                        return
                    if (
                        deadline_seconds > 0
                        and time.monotonic() - started_at > deadline_seconds
                    ):
                        raise GenerationError(
                            "generation_timeout",
                            "Generation took longer than the configured deadline. "
                            "Please try again with a shorter request.",
                        )
                    if self.controller is not None and self.controller.has_guidance():
                        break

                    if isinstance(event, ReasoningDelta):
                        result.reasoning += event.text
                        result.reasoning_chars += len(event.text)
                        if not reasoning_started:
                            reasoning_started = True
                            yield FeatureEvent(
                                "status",
                                "The model is reasoning before writing its answer...",
                            )
                        now = time.monotonic()
                        if now - last_progress >= PROGRESS_INTERVAL_SECONDS:
                            last_progress = now
                            yield self._progress_event(
                                result,
                                "reasoning",
                                attempt_started_at,
                                request_count,
                            )
                        yield FeatureEvent("reasoning", text=event.text)
                        continue

                    if isinstance(event, TextDelta):
                        result.content += event.text
                        streamed_content += event.text
                        if not content_started:
                            content_started = True
                            if self.role.announce_writing:
                                yield FeatureEvent(
                                    "status",
                                    "Writing the final response...",
                                )
                        now = time.monotonic()
                        if now - last_progress >= PROGRESS_INTERVAL_SECONDS:
                            last_progress = now
                            yield self._progress_event(
                                result,
                                "writing",
                                attempt_started_at,
                                request_count,
                            )
                        yield FeatureEvent("content", text=event.text)
                        continue

                    if isinstance(event, Completed):
                        result.finish_reason = event.reason
                        result.usage = _merge_usage(result.usage, event.usage)
                        result.provider_completed = event.signalled
                        completed = True
                        break

                    if isinstance(event, Failed):
                        raise GenerationError(
                            event.code,
                            event.message,
                            retryable=event.retryable,
                        )
            except GenerationError:
                raise
            except Exception as exc:
                if self._cancelled():
                    result.finish_reason = "cancelled"
                    self.result = result
                    return
                logger.exception(
                    "generation.provider.failed role=%s",
                    self.role.name,
                )
                raise GenerationError(
                    "provider_error",
                    explain_ollama_error(exc, self.role.model),
                    retryable=True,
                ) from exc
            finally:
                close = getattr(iterator, "close", None)
                if close is not None:
                    close()

            if self._cancelled():
                result.finish_reason = "cancelled"
                self.result = result
                return

            if (
                self.controller is not None
                and self.controller.has_guidance()
            ):
                instructions = self.controller.take_guidance()
                if instructions:
                    guidance_count += 1
                    if guidance_count > MAX_GUIDANCE_UPDATES:
                        last_error = GenerationError(
                            "guidance_limit",
                            "Too many guidance updates were sent for one solve. "
                            "Please try again.",
                            retryable=False,
                        )
                        break
                    result.guidance_applied = guidance_count
                    yield FeatureEvent(
                        "guidance",
                        text="Applying your guidance and continuing...",
                        payload={"guidance": instructions},
                    )
                    messages = self._continuation_messages(
                        content=result.content,
                        reasoning=result.reasoning,
                        guidance=instructions,
                        reason="guidance",
                        prior_guidance=applied_guidance,
                    )
                    applied_guidance.extend(instructions)
                    result.content = ""
                    streamed_content = ""
                    content_started = False
                    result.provider_completed = False
                    result.finish_reason = "unknown"
                    result.sentinel_found = True
                    yield FeatureEvent(
                        "replace",
                        payload={"channel": "content", "text": ""},
                    )
                    continue

            if result.finish_reason == "cancelled":
                self.result = result
                return
            if not completed:
                result.finish_reason = "incomplete"

            if result.finish_reason == "length":
                if length_continuations >= max_length_continuations:
                    result.finish_reason = "incomplete"
                    last_error = GenerationError(
                        "incomplete_stream",
                        "The model did not finish the solution before the "
                        "continuation limit was reached. Please try again.",
                        retryable=False,
                    )
                    break
                length_continuations += 1
                result.continuations = length_continuations
                yield FeatureEvent(
                    "warning",
                    text=(
                        "The model reached the current segment limit. "
                        "Continuing from its previous reasoning and draft..."
                    ),
                    payload={
                        "code": "continuing",
                        "attempt": length_continuations + 1,
                    },
                )
                yield FeatureEvent(
                    "continuation",
                    payload={
                        "reason": "length",
                        "attempt": length_continuations + 1,
                    },
                )
                messages = self._continuation_messages(
                    content=result.content,
                    reasoning=result.reasoning,
                    guidance=[],
                    reason="length",
                    prior_guidance=applied_guidance,
                )
                result.finish_reason = "unknown"
                continue

            cleaned_content, sentinel_found = strip_completion_marker(result.content)
            cleaned_content = strip_technique_markers(cleaned_content)
            if self.role.name == "solver":
                cleaned_content = strip_model_commentary(cleaned_content)
            result.content = cleaned_content
            result.sentinel_found = sentinel_found

            error = self._completion_error(result)
            if error is None:
                result.complete = True
                self.result = result
                if cleaned_content != streamed_content:
                    yield FeatureEvent(
                        "replace",
                        payload={"channel": "content", "text": cleaned_content},
                    )
                if self.require_sentinel and not sentinel_found:
                    # Only reachable for lightweight test/mock streams that do
                    # not report provider completion metadata. Record it so the
                    # UI can explain why the answer is still usable.
                    result.warnings.append(
                        "The model omitted the completion marker, but its output "
                        "ended normally and passed validation."
                    )
                token = ""
                if self.store_result:
                    token = stash_generation(
                        result.content,
                        kind=self.role.name,
                        complete=True,
                        finish_reason=result.finish_reason,
                        warnings=result.warnings,
                    )
                logger.info(
                    "generation.complete role=%s model=%s reason=%s attempts=%s "
                    "chars=%s reasoning_chars=%s continuations=%s guidance=%s",
                    self.role.name,
                    self.role.model,
                    result.finish_reason,
                    request_count,
                    result.content_chars,
                    result.reasoning_chars,
                    result.continuations,
                    result.guidance_applied,
                )
                done_payload = {
                    "complete": True,
                    "reason": result.finish_reason,
                    "usage": _usage_payload(result.usage),
                    "chars": result.content_chars,
                    "reasoning_chars": result.reasoning_chars,
                    "attempts": request_count,
                    "continuations": result.continuations,
                    "guidance_applied": result.guidance_applied,
                    "warnings": result.warnings,
                    "result_token": token,
                }
                if self.controller is not None:
                    done_payload["run_id"] = self.controller.run_id
                    self.controller.close()
                yield FeatureEvent("done", payload=done_payload)
                return

            last_error = error
            result.warnings.append(str(error))
            logger.warning(
                "generation.incomplete role=%s model=%s reason=%s chars=%s "
                "reasoning_chars=%s num_predict=%s num_ctx=%s elapsed_seconds=%.2f "
                "code=%s",
                self.role.name,
                self.role.model,
                result.finish_reason,
                result.content_chars,
                result.reasoning_chars,
                _output_limit(self.options, self.role) or "unlimited",
                self.role.num_ctx,
                time.monotonic() - attempt_started_at,
                error.code,
            )

            if error.retryable and retry_count < self.max_attempts - 1:
                retry_count += 1
                message = (
                    f"{error} Retrying with a larger output budget "
                    f"({retry_count + 1}/{self.max_attempts})..."
                )
                yield FeatureEvent(
                    "warning",
                    text=message,
                    payload={
                        "code": error.code,
                        "retryable": error.retryable,
                    },
                )
                yield FeatureEvent("reset", payload={"channel": "content"})
                if result.reasoning:
                    yield FeatureEvent("reset", payload={"channel": "reasoning"})
                options = _retry_options(options, self.role.retry_multiplier)
                messages = [dict(message) for message in self.messages]
                if applied_guidance:
                    guide_block = "\n".join(f"- {item}" for item in applied_guidance)
                    messages.append({
                        "role": "user",
                        "content": (
                            "The user gave this guidance for the solve; keep "
                            f"following it:\n{guide_block}"
                        ),
                    })
                streamed_content = ""
                result.content = ""
                result.reasoning = ""
                result.reasoning_chars = 0
                result.finish_reason = "unknown"
                result.sentinel_found = True
                result.complete = False
                result.provider_completed = False
                reasoning_started = False
                content_started = False
                continue
            break

        assert last_error is not None
        self.result = result
        result.complete = False
        result.finish_reason = "failed"
        raise last_error

    def run(self) -> GenerationResult:
        """Consume the event stream without forwarding it to a UI."""
        for _ in self.events():
            pass
        return self.result

    def _progress_event(
        self,
        result: GenerationResult,
        stage: str,
        started_at: float,
        attempt: int,
    ) -> FeatureEvent:
        estimated_tokens = result.usage.eval_count
        if not estimated_tokens:
            estimated_tokens = (result.content_chars + result.reasoning_chars) // 4
        limit = _output_limit(self.options, self.role)
        payload: dict[str, Any] = {
            "stage": stage,
            "elapsed_seconds": round(time.monotonic() - started_at, 1),
            "chars": result.content_chars,
            "reasoning_chars": result.reasoning_chars,
            "attempt": attempt,
        }
        if limit is None:
            # Unlimited generation has no budget to report. Keep the stream
            # quiet instead of showing "limit -1" or a misleading token cap.
            return FeatureEvent("progress", payload=payload)
        payload["tokens"] = estimated_tokens
        payload["tokens_estimated"] = not bool(result.usage.eval_count)
        payload["limit"] = limit
        return FeatureEvent("progress", payload=payload)

    def _completion_error(self, result: GenerationResult) -> GenerationError | None:
        if result.finish_reason in {"length", "incomplete", "unknown"}:
            return GenerationError(
                "incomplete_stream",
                "The model stream ended before the response was complete. "
                "Please try again.",
                retryable=False,
            )
        if not result.content.strip():
            return GenerationError(
                "empty_output",
                "The model returned no usable final answer.",
            )
        if self.require_sentinel and result.provider_completed and not result.sentinel_found:
            return GenerationError(
                "completion_marker_missing",
                "The model stopped before confirming that its answer was "
                "complete. Please try again.",
            )
        if self.validate_latex_output:
            try:
                normalized = normalize_latex(result.content)
                if self.role.name == "solver":
                    # Solver output may open with \title{...}, which the PDF
                    # pipeline moves into the preamble before validation.
                    from utility_scripts.pdf import _extract_latex_title

                    _, normalized = _extract_latex_title(normalized)
            except Exception as exc:
                return GenerationError(
                    "latex_normalization_failed",
                    f"The generated LaTeX could not be normalized: {exc}",
                )
            issues = validate_latex(normalized)
            if issues:
                issue = issues[0]
                result.diagnostics.extend(
                    issue.user_message() for issue in issues
                )
                return GenerationError(
                    "latex_validation",
                    "The model produced invalid LaTeX: " + issue.user_message(),
                )
        return None
