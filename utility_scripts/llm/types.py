"""Typed model events and generation results.

Provider adapters translate their native streaming payloads into these small
types.  Callers can then make completion decisions without depending on
Ollama-specific fields such as ``message.thinking`` or ``done_reason``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, TypeAlias


@dataclass(frozen=True)
class Usage:
    """Token and timing metadata reported by a model provider."""

    eval_count: int = 0
    prompt_eval_count: int = 0
    eval_duration_ns: int = 0
    prompt_eval_duration_ns: int = 0


@dataclass(frozen=True)
class TextDelta:
    """Final-answer text emitted by the model."""

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """Private reasoning text emitted by a thinking model."""

    text: str


@dataclass(frozen=True)
class Completed:
    """The provider reached the end of a stream."""

    reason: Literal["stop", "length", "cancelled", "incomplete", "unknown"] = "stop"
    usage: Usage = field(default_factory=Usage)
    # False for lightweight test doubles that simply end an iterator without
    # provider completion metadata. Real streams set this through a done event.
    signalled: bool = True


@dataclass(frozen=True)
class Failed:
    """The provider could not finish the stream cleanly."""

    code: str
    message: str
    retryable: bool = True


ModelEvent: TypeAlias = TextDelta | ReasoningDelta | Completed | Failed


@dataclass
class GenerationResult:
    """Accumulated model output and completion diagnostics."""

    content: str = ""
    reasoning: str = ""
    reasoning_chars: int = 0
    complete: bool = False
    finish_reason: str = "unknown"
    usage: Usage = field(default_factory=Usage)
    warnings: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    attempts: int = 0
    continuations: int = 0
    guidance_applied: int = 0
    sentinel_found: bool = True
    provider_completed: bool = False

    @property
    def content_chars(self) -> int:
        return len(self.content)


class GenerationError(RuntimeError):
    """A user-facing generation failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str, *, retryable: bool = True):
        self.code = code
        self.retryable = retryable
        super().__init__(message)
