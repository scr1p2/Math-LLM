"""Ollama implementation of the provider-neutral chat contracts."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Any

from utility_scripts.llm.providers.base import ChatRequest, ChatResult
from utility_scripts.llm.types import (
    Completed,
    Failed,
    ReasoningDelta,
    TextDelta,
    Usage,
)

logger = logging.getLogger(__name__)


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _message_parts(chunk: Any) -> tuple[str, str]:
    message = _field(chunk, "message", {}) or {}
    content = _field(message, "content", "") or ""
    thinking = _field(message, "thinking", "") or ""
    if not isinstance(content, str):
        content = str(content)
    if not isinstance(thinking, str):
        thinking = str(thinking)
    return content, thinking


def _usage(chunk: Any) -> Usage:
    return Usage(
        eval_count=int(_field(chunk, "eval_count", 0) or 0),
        prompt_eval_count=int(_field(chunk, "prompt_eval_count", 0) or 0),
        eval_duration_ns=int(_field(chunk, "eval_duration", 0) or 0),
        prompt_eval_duration_ns=int(_field(chunk, "prompt_eval_duration", 0) or 0),
    )


def _normalize_stream(
    response_iter: Iterator[Any],
    cancellation_event: Any = None,
) -> Iterator[Any]:
    """Translate native Ollama chunks into provider-neutral events."""
    iterator = iter(response_iter)
    saw_completion_metadata = False
    completed = False
    try:
        while cancellation_event is None or not cancellation_event.is_set():
            try:
                chunk = next(iterator)
            except StopIteration:
                break

            if cancellation_event is not None and cancellation_event.is_set():
                break

            content, thinking = _message_parts(chunk)
            if thinking:
                yield ReasoningDelta(thinking)
            if content:
                yield TextDelta(content)

            # Real Ollama chunks expose ``done``.  A mock or a minimal test
            # double may not, in which case clean exhaustion is treated as stop.
            done_marker = _field(chunk, "done", None)
            if done_marker is not None:
                saw_completion_metadata = True
            if done_marker:
                completed = True
                reason = _field(chunk, "done_reason", None) or "stop"
                if reason not in {"stop", "length", "cancelled"}:
                    reason = "unknown"
                yield Completed(reason=reason, usage=_usage(chunk))
                return

        if cancellation_event is not None and cancellation_event.is_set():
            yield Completed(reason="cancelled")
            return

        # A real stream that ends without its final done chunk is incomplete.
        # Mock streams without completion metadata are treated as stopping
        # normally so focused unit tests remain simple.
        yield Completed(
            reason="incomplete" if saw_completion_metadata else "stop",
            usage=Usage(),
            signalled=saw_completion_metadata,
        )
    finally:
        if cancellation_event is not None and cancellation_event.is_set() and not completed:
            logger.info("ollama.stream.cancelled response_close_requested=true")
        close = getattr(iterator, "close", None)
        if close is not None:
            close()


class OllamaProvider:
    """Provider adapter backed by the shared Ollama client."""

    def stream(self, request: ChatRequest) -> Iterator[Any]:
        # Import the module (not the function) so existing test patches of
        # ``utility_scripts.ollama.get_client`` keep working.
        import httpx

        import utility_scripts.ollama as ollama_module

        client = ollama_module.get_client()
        kwargs: dict[str, Any] = {
            "model": request.model,
            "messages": request.messages,
            "options": request.options,
            "think": request.think,
            "keep_alive": request.keep_alive or ollama_module.settings.OLLAMA_KEEP_ALIVE,
            "stream": True,
        }
        if request.format is not None:
            kwargs["format"] = request.format
        started_at = time.monotonic()
        saw_output = False
        try:
            response_iter = client.chat(**kwargs)
            for event in _normalize_stream(
                response_iter,
                cancellation_event=request.cancellation_event,
            ):
                saw_output = True
                yield event
        except httpx.TimeoutException as exc:
            configured_timeout = getattr(
                ollama_module.settings,
                "OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS",
                0,
            )
            phase = "mid_stream" if saw_output else "first_response"
            logger.warning(
                "ollama.stream.timeout model=%s phase=%s timeout_seconds=%s "
                "elapsed_seconds=%.2f error=%s",
                request.model,
                phase,
                configured_timeout,
                time.monotonic() - started_at,
                type(exc).__name__,
            )
            # A stalled stream will not recover by waiting longer, so do not
            # spend another full timeout on an automatic retry.
            if isinstance(exc, httpx.ReadTimeout) and configured_timeout and configured_timeout > 0:
                if phase == "first_response":
                    message = (
                        f"Ollama did not start responding within "
                        f"{configured_timeout:g} seconds. It may still be loading "
                        "the model or processing the prompt. Wait a moment and try "
                        "again, or raise OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS "
                        "(set it to 0 for no timeout)."
                    )
                else:
                    message = (
                        f"Ollama stopped sending data for "
                        f"{configured_timeout:g} seconds. It may be low on memory "
                        "or still reasoning. Please try again, or raise "
                        "OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS "
                        "(set it to 0 for no timeout)."
                    )
            elif isinstance(exc, httpx.ReadTimeout):
                message = (
                    "Ollama stopped responding. It may still be loading the "
                    "model or processing the prompt. Please try again."
                )
            else:
                message = ollama_module.explain_ollama_error(exc, request.model)
            yield Failed(
                "stream_timeout",
                message,
                retryable=False,
            )

    def complete(self, request: ChatRequest) -> ChatResult:
        import utility_scripts.ollama as ollama_module

        client = ollama_module.get_client()
        kwargs: dict[str, Any] = {
            "model": request.model,
            "messages": request.messages,
            "options": request.options,
            "think": request.think,
            "keep_alive": request.keep_alive or ollama_module.settings.OLLAMA_KEEP_ALIVE,
            "stream": False,
        }
        if request.format is not None:
            kwargs["format"] = request.format
        response = client.chat(**kwargs)
        content, thinking = _message_parts(response)
        reason = _field(response, "done_reason", None) or "stop"
        return ChatResult(
            content=content,
            thinking=thinking,
            usage=_usage(response),
            finish_reason=reason,
        )
