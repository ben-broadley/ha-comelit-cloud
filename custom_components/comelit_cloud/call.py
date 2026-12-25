"""The call in progress, so that opening the camera during a ring joins that call."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .const import CALL_MAX, EVENT_ANSWERED, EVENT_MISSED_CALL, EVENT_RING


@dataclass
class Call:
    """One doorbell call."""

    call_id: str
    endpoint_id: str
    started: float
    ours: bool = False  # Home Assistant opened the audio/video of this call


class CallTracker:
    """Remembers the current call from the doorbell events."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._call: Call | None = None

    @property
    def current(self) -> Call | None:
        if self._call and self._clock() - self._call.started > CALL_MAX:
            self._call = None
        return self._call

    def handle(self, event: dict) -> None:
        """Update from a doorbell event."""
        kind = event.get("event_type")
        call_id = str(event.get("call_id") or "")
        if kind == EVENT_RING:
            self._call = Call(call_id, str(event.get("endpoint_id") or ""), self._clock())
            return
        call = self._call
        if call is None or (call_id and call.call_id and call_id != call.call_id):
            return
        # "Answered" is also reported for a call Home Assistant itself answered.
        if kind == EVENT_MISSED_CALL or (kind == EVENT_ANSWERED and not call.ours):
            self._call = None
