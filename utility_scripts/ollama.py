"""Shared Ollama client, streaming helpers, and error translation."""

from __future__ import annotations

import atexit
import logging
from collections.abc import Iterator
from functools import lru_cache
from threading import Event
from typing import Any

import httpx
import ollama
from django.conf import settings
from ollama import Client

logger = logging.getLogger(__name__)


def _optional_timeout(seconds: float | int | None) -> float | None:
    """Translate zero or a missing value into an unlimited read timeout."""
    if seconds is None:
        return None
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def create_client(
    timeout: float | httpx.Timeout | None = None,
    *,
    read_timeout: float | int | None = None,
) -> Client:
    """Build a client for the configured host, with optional authentication.

    ``timeout`` preserves the existing whole-request timeout used by startup
    checks. Otherwise the connect/write/pool limits stay finite while the read
    timeout defaults to the configured stream limit; zero means unlimited.
    """
    api_key = getattr(settings, "OLLAMA_API_KEY", "")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
    if timeout is not None:
        client_timeout = timeout
    else:
        if read_timeout is None:
            read_timeout = getattr(
                settings,
                "OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS",
                0,
            )
        client_timeout = httpx.Timeout(
            connect=settings.OLLAMA_CONNECT_TIMEOUT_SECONDS,
            read=_optional_timeout(read_timeout),
            write=settings.OLLAMA_WRITE_TIMEOUT_SECONDS,
            pool=settings.OLLAMA_POOL_TIMEOUT_SECONDS,
        )
    return Client(
        host=settings.OLLAMA_HOST,
        timeout=client_timeout,
        headers=headers,
    )


@lru_cache(maxsize=1)
def get_client() -> Client:
    """Return one shared, thread-safe Ollama client for the process."""
    return create_client()


def close_client() -> None:
    """Close the shared client at process shutdown."""
    if get_client.cache_info().currsize:
        get_client().close()
        get_client.cache_clear()


atexit.register(close_client)


def stream_ollama_text(
    response_iter: Iterator[Any],
    *,
    cancellation_event: Event | None = None,
) -> Iterator[str]:
    """Compatibility wrapper returning only final-answer text chunks.

    New code should consume :class:`utility_scripts.llm.types.ModelEvent`
    values from the provider adapter so completion and reasoning metadata stay
    available.  This wrapper intentionally discards those events for callers
    that only need text.
    """
    # Lazy import keeps module-level imports independent and avoids a cycle
    # with the provider adapter that resolves this module for the client.
    from utility_scripts.llm.providers.ollama import _normalize_stream
    from utility_scripts.llm.types import TextDelta

    for event in _normalize_stream(
        response_iter,
        cancellation_event=cancellation_event,
    ):
        if isinstance(event, TextDelta):
            yield event.text


def chat_stream(
    *,
    model: str,
    messages: list[dict],
    options: dict | None = None,
    think: bool | None = None,
    keep_alive: str | float | None = None,
    cancellation_event: Event | None = None,
) -> Iterator[str]:
    """Stream final-answer text from one Ollama chat request."""
    client = get_client()
    response_iter = client.chat(
        model=model,
        messages=messages,
        options=options,
        think=think,
        keep_alive=keep_alive or settings.OLLAMA_KEEP_ALIVE,
        stream=True,
    )
    yield from stream_ollama_text(
        response_iter,
        cancellation_event=cancellation_event,
    )


def chat_once(
    *,
    model: str,
    messages: list[dict],
    options: dict | None = None,
    think: bool | None = None,
    keep_alive: str | float | None = None,
    format: str | dict | None = None,
    client: Client | None = None,
) -> str:
    """Run one non-streaming chat request and return its message content.

    Used for short tasks such as math-problem classification, where streaming
    the response provides no user-visible benefit. Callers with a dedicated
    timeout can pass their own client.
    """
    client = client or get_client()
    response = client.chat(
        model=model,
        messages=messages,
        options=options,
        think=think,
        keep_alive=keep_alive or settings.OLLAMA_KEEP_ALIVE,
        stream=False,
        format=format,
    )
    message = getattr(response, "message", None)
    if isinstance(message, dict):
        content = message.get("content", "") or ""
        thinking = message.get("thinking", "") or ""
    else:
        content = getattr(message, "content", "") or ""
        thinking = getattr(message, "thinking", "") or ""
    # Some reasoning models put the only usable text in the thinking channel
    # when a non-streaming request cannot finish its final answer. Returning it
    # lets the validator parse a JSON verdict when one is present instead of
    # reporting a mysterious empty response.
    return content or thinking


def installed_models(client: Client | None = None) -> set[str]:
    """Return the names of models installed in the configured Ollama host."""
    response = (client or get_client()).list()
    return {
        getattr(model, "model", None) or getattr(model, "name", "")
        for model in response.models
    }


def model_capabilities(model: str, client: Client | None = None) -> tuple[str, ...]:
    """Return the capability labels reported by Ollama for a model."""
    return tuple((client or get_client()).show(model).capabilities or ())


def audit_models(client: Client | None = None) -> list[str]:
    """Return human-readable problems with the configured models.

    The returned list is empty when the text and vision models are installed
    and the vision model reports the ``vision`` capability.
    """
    client = client or get_client()
    installed = installed_models(client)
    problems: list[str] = []

    for setting_name in ("OLLAMA_VISION_MODEL", "OLLAMA_TEXT_MODEL"):
        model = getattr(settings, setting_name)
        if model not in installed:
            problems.append(
                f"{model} is not installed (run `ollama pull {model}`)."
            )

    vision_model = settings.OLLAMA_VISION_MODEL
    if vision_model in installed:
        capabilities = model_capabilities(vision_model, client)
        if capabilities and "vision" not in capabilities:
            problems.append(
                f"{vision_model} does not report the 'vision' capability; "
                "install a multimodal model and update OLLAMA_VISION_MODEL."
            )

    return problems


def explain_ollama_error(exc: BaseException, model: str) -> str:
    """Return a user-facing, actionable message for an Ollama failure."""
    message = str(exc)
    lowered = message.lower()

    if (
        "image input is not supported" in lowered
        or "mmproj" in lowered
        or "does not support images" in lowered
    ):
        return (
            f"The configured Ollama vision model '{model}' does not support "
            "image input. Install a multimodal model and update "
            "OLLAMA_VISION_MODEL."
        )

    if isinstance(exc, ollama.ResponseError):
        status_code = getattr(exc, "status_code", -1)
        if status_code == 404 or "not found" in lowered:
            return (
                f"Model '{model}' is not installed. "
                f"Run `ollama pull {model}` and try again."
            )
        if (
            "out of memory" in lowered
            or "insufficient memory" in lowered
            or "more system memory" in lowered
            or "not enough memory" in lowered
        ):
            return (
                "Ollama ran out of memory. Close other applications or use a "
                "smaller model, then try again."
            )
        if "context length" in lowered or "too large" in lowered:
            return (
                "The request exceeds the model's context window. Reduce the "
                "number of problems or concepts, or raise the model's num_ctx."
            )
        return f"Ollama reported an error for model '{model}': {message}"

    if isinstance(exc, httpx.TimeoutException):
        return (
            "Ollama did not respond in time. It may still be loading the model; "
            "wait a moment and try again. If this keeps happening, use a smaller "
            "or faster model, or raise the configured model timeout."
        )

    if isinstance(exc, (httpx.ConnectError, ConnectionError)):
        return (
            "Could not connect to Ollama. Make sure the Ollama app is running "
            "(or run `ollama serve`) and that OLLAMA_HOST points to its API "
            "(default: http://localhost:11434)."
        )

    if isinstance(exc, ollama.RequestError):
        return f"Ollama rejected the request for model '{model}': {message}"

    return f"Ollama request for model '{model}' failed: {message}"
