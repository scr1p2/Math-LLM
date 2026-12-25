"""Parse structured mathematical technique markers from model reasoning."""

from __future__ import annotations

import re
from dataclasses import dataclass

TECHNIQUE_MARKER_START = "[[MATHLLM-TECHNIQUE:"
TECHNIQUE_MARKER_END = "]]"
MAX_MARKER_BUFFER = 600
MAX_TECHNIQUE_NAME = 80
MAX_NOTE_LENGTH = 180

_STATE_ALIASES = {
    "trying": "trying",
    "try": "trying",
    "attempting": "trying",
    "attempt": "trying",
    "using": "trying",
    "considering": "trying",
    "worked": "worked",
    "works": "worked",
    "worked out": "worked",
    "success": "worked",
    "successful": "worked",
    "used": "worked",
    "solved": "worked",
    "confirm": "worked",
    "confirmed": "worked",
    "abandoned": "abandoned",
    "abandon": "abandoned",
    "failed": "abandoned",
    "fail": "abandoned",
    "rejected": "abandoned",
    "discarded": "abandoned",
    "discard": "abandoned",
    "ruled out": "abandoned",
}


@dataclass(frozen=True)
class TechniqueUpdate:
    name: str
    state: str
    note: str = ""
    known: bool = True

    def as_payload(self, *, source: str = "model") -> dict:
        payload = {
            "name": self.name,
            "state": self.state,
            "source": source,
        }
        if self.note:
            payload["note"] = self.note
        if not self.known:
            payload["known"] = False
        return payload


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _clean_fragment(value: str, limit: int) -> str:
    cleaned = " ".join(value.replace("\r", " ").replace("\n", " ").split())
    return cleaned.strip(" \t-:;,.")[:limit]


class TechniqueMarkerParser:
    """Split streamed reasoning into visible text and technique updates.

    Markers can span multiple model chunks; the parser holds only a possible
    partial marker at the end of the buffer.
    """

    def __init__(self, known_techniques: tuple[str, ...] = ()):
        self.known_techniques = tuple(known_techniques)
        self._known = {
            _normalize_key(technique): technique
            for technique in self.known_techniques
        }
        self._buffer = ""

    def feed(self, text: str) -> list[tuple[str, object]]:
        if not text:
            return []
        self._buffer += text
        output: list[tuple[str, object]] = []
        while self._buffer:
            upper = self._buffer.upper()
            start = upper.find(TECHNIQUE_MARKER_START)
            if start == -1:
                keep = self._partial_prefix_length()
                emit = self._buffer[:-keep] if keep else self._buffer
                if emit:
                    output.append(("text", emit))
                self._buffer = self._buffer[-keep:] if keep else ""
                break

            if start > 0:
                output.append(("text", self._buffer[:start]))
                self._buffer = self._buffer[start:]

            end = self._buffer.find(TECHNIQUE_MARKER_END, len(TECHNIQUE_MARKER_START))
            if end == -1:
                if len(self._buffer) > MAX_MARKER_BUFFER:
                    # Not a valid marker; flush one marker prefix as normal text
                    # so malformed model output cannot hide later reasoning.
                    output.append(("text", self._buffer[: len(TECHNIQUE_MARKER_START)]))
                    self._buffer = self._buffer[len(TECHNIQUE_MARKER_START):]
                    continue
                break

            inner = self._buffer[len(TECHNIQUE_MARKER_START):end]
            self._buffer = self._buffer[end + len(TECHNIQUE_MARKER_END):]
            update = self._parse_marker(inner)
            if update is not None:
                output.append(("technique", update))
        return output

    def flush(self) -> list[tuple[str, object]]:
        if not self._buffer:
            return []
        buffered = self._buffer
        self._buffer = ""
        upper = buffered.upper()
        if (
            upper.startswith(TECHNIQUE_MARKER_START)
            or TECHNIQUE_MARKER_START.startswith(upper)
        ):
            # Drop a dangling partial marker rather than leaking it into the
            # visible reasoning stream.
            return []
        return [("text", buffered)]

    def _partial_prefix_length(self) -> int:
        upper = self._buffer.upper()
        max_size = min(len(upper), len(TECHNIQUE_MARKER_START) - 1)
        for size in range(max_size, 0, -1):
            if upper.endswith(TECHNIQUE_MARKER_START[:size]):
                return size
        return 0

    def _parse_marker(self, inner: str) -> TechniqueUpdate | None:
        parts = inner.split("|", 2)
        if len(parts) < 2:
            return None
        raw_name = parts[0]
        raw_state = " ".join(parts[1].lower().split())
        raw_state = raw_state.strip(" \t\r\n:;,.!-")
        state = _STATE_ALIASES.get(raw_state, "")
        if not state:
            return None

        raw_name = _clean_fragment(raw_name, MAX_TECHNIQUE_NAME)
        if not raw_name:
            return None
        key = _normalize_key(raw_name)
        canonical = self._known.get(key)
        known = canonical is not None
        name = canonical if canonical is not None else raw_name
        note = ""
        if len(parts) > 2:
            note = _clean_fragment(parts[2], MAX_NOTE_LENGTH)
        return TechniqueUpdate(name=name, state=state, note=note, known=known)


def strip_technique_markers(text: str) -> str:
    """Remove any technique markers that leaked into visible model content."""
    if not text or "MATHLLM-TECHNIQUE" not in text.upper():
        return text
    parser = TechniqueMarkerParser()
    output: list[str] = []
    for kind, value in [*parser.feed(text), *parser.flush()]:
        if kind == "text" and isinstance(value, str):
            output.append(value)
    return "".join(output)


def derive_techniques_used(
    content: str,
    known_techniques: tuple[str, ...],
) -> list[str]:
    """Best-effort taxonomy fallback for models that emit no reasoning markers."""
    lowered = (content or "").lower()
    if not lowered:
        return []
    found: list[str] = []
    for technique in known_techniques:
        needle = " ".join(technique.lower().split())
        if needle and needle in lowered:
            found.append(technique)
    return found
