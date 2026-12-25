"""Per-run controls for cancelling and steering an active generation."""

from __future__ import annotations

from collections import deque
from secrets import token_urlsafe
from threading import Event, Lock

MAX_FEEDBACK_MESSAGES = 4
MAX_FEEDBACK_LENGTH = 500


class RunController:
    """Thread-safe cancellation and live guidance state for one model run."""

    def __init__(
        self,
        *,
        run_id: str | None = None,
        cancellation_event: Event | None = None,
        max_feedback: int = MAX_FEEDBACK_MESSAGES,
    ):
        self.run_id = run_id or token_urlsafe(12)
        self.cancellation_event = cancellation_event or Event()
        self.steer_event = Event()
        self.max_feedback = max(1, max_feedback)
        self._feedback: deque[str] = deque()
        self._lock = Lock()
        self._closed = False

    def submit(self, comment: str) -> bool:
        """Queue a user comment and wake the model loop to apply it."""
        text = " ".join(str(comment or "").split())
        if not text or len(text) > MAX_FEEDBACK_LENGTH:
            return False
        with self._lock:
            if self._closed or len(self._feedback) >= self.max_feedback:
                return False
            self._feedback.append(text)
            self.steer_event.set()
            return True

    def take_guidance(self) -> list[str]:
        """Return and clear all queued guidance comments."""
        with self._lock:
            if not self._feedback:
                return []
            items = list(self._feedback)
            self._feedback.clear()
            self.steer_event.clear()
            return items

    def has_guidance(self) -> bool:
        with self._lock:
            return bool(self._feedback)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._feedback)

    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def cancel(self) -> None:
        self.cancellation_event.set()
        self.steer_event.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._feedback.clear()
            self.steer_event.clear()


_RUNS: dict[str, RunController] = {}
_RUNS_LOCK = Lock()
_MAX_ACTIVE_RUNS = 50


def register_run(controller: RunController) -> None:
    """Register a live run so the guidance endpoint can reach it."""
    with _RUNS_LOCK:
        while len(_RUNS) >= _MAX_ACTIVE_RUNS:
            oldest = next(iter(_RUNS))
            _RUNS.pop(oldest, None)
        _RUNS[controller.run_id] = controller


def unregister_run(run_id: str) -> None:
    with _RUNS_LOCK:
        _RUNS.pop(run_id, None)


def get_run(run_id: str) -> RunController | None:
    if not run_id:
        return None
    with _RUNS_LOCK:
        return _RUNS.get(run_id)


def clear_runs() -> None:
    """Test helper: remove all registered runs and close them."""
    with _RUNS_LOCK:
        controllers = list(_RUNS.values())
        _RUNS.clear()
    for controller in controllers:
        controller.close()
