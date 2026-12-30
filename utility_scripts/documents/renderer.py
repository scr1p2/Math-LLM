"""Renderer and compiler protocols for replaceable document backends."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class DocumentSource:
    """Validated content plus presentation metadata for one export."""

    content: str
    kind: str
    fallback_title: str
    model: str = ""
    elapsed_seconds: float | None = None
    branch: str | None = None
    techniques: tuple[str, ...] = ()
    started_at: datetime | None = None
    finished_at: datetime | None = None
    display_timezone: str | None = None
    extract_answers: bool = True
    include_solutions: bool | None = None
    metadata: dict = field(default_factory=dict)
    problem: str = ""


class DocumentRenderer(Protocol):
    """Turn a validated document source into bytes."""

    def render(self, source: DocumentSource) -> bytes:
        ...


class DocumentCompiler(Protocol):
    """Compile one prepared source file into bytes."""

    def compile(self, source_path) -> bytes:
        ...
