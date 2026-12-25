"""Provider-neutral chat request and result contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event
from typing import Any, Iterator, Protocol

from utility_scripts.llm.types import ModelEvent, Usage


@dataclass(frozen=True)
class ChatRequest:
    """One model request independent of the provider implementation."""

    model: str
    messages: list[dict[str, Any]]
    options: dict[str, Any] | None = None
    think: bool | None = None
    keep_alive: str | float | None = None
    format: str | dict | None = None
    cancellation_event: Event | None = None


@dataclass
class ChatResult:
    """The accumulated result of a non-streaming model request."""

    content: str = ""
    thinking: str = ""
    usage: Usage = field(default_factory=Usage)
    finish_reason: str = "unknown"


class ChatProvider(Protocol):
    """Minimal interface implemented by every model backend."""

    def stream(self, request: ChatRequest) -> Iterator[ModelEvent]:
        ...

    def complete(self, request: ChatRequest) -> ChatResult:
        ...
