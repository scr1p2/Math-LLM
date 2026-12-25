"""Structured feature-stream events shared by the backend and the browser.

The original stream used ``(event_type, text)`` tuples.  Those tuples remain
supported for compatibility, but new code can emit a :class:`FeatureEvent`
with a JSON-safe payload so the UI can receive completion metadata, metrics,
warnings, and result tokens without overloading ``text``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FeatureEvent:
    """One server-sent event destined for the feature UI."""

    type: str
    text: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    def as_payload(self) -> dict[str, Any]:
        payload = {"type": self.type}
        if self.text:
            payload["text"] = self.text
        payload.update(self.payload)
        return payload


def event_to_payload(event: Any) -> dict[str, Any]:
    """Normalize legacy tuples, feature events, and mappings for SSE output."""
    if isinstance(event, FeatureEvent):
        return event.as_payload()
    if isinstance(event, dict):
        return dict(event)
    if isinstance(event, tuple) and len(event) >= 2:
        event_type, value = event[0], event[1]
        payload = {"type": str(event_type)}
        if value is not None:
            payload["text"] = value if isinstance(value, str) else str(value)
        if len(event) > 2 and isinstance(event[2], dict):
            payload.update(event[2])
        return payload
    raise TypeError(f"Unsupported feature stream event: {event!r}")
