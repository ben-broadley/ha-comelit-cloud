"""Live audio and video: signalling between a Home Assistant viewer and Comelit.

Only the connection details pass through here. Sound and pictures go directly between the
viewer's browser or phone and the intercom, in both directions.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .api import ComelitClient, ComelitError
from .sdp import OfferBuilder, media_directions

_LOGGER = logging.getLogger(__name__)
POLL = 0.1
# An intercom refuses a new session (HTTP 5xx) for 10-15 s after the previous one ended.
# Home Assistant's player waits 20 s for an answer, so stop trying before that.
BUSY_RETRY_DELAY = 3.0
BUSY_GIVE_UP = 15.0


class IntercomBusyError(ComelitError):
    """The intercom keeps refusing a session."""


class NoNetworkPathError(ComelitError):
    """The viewer offered no address the intercom could reach."""


class SessionClosedError(ComelitError):
    """The viewer left before the session was set up."""


@dataclass
class _Pending:
    builder: OfferBuilder
    started: float


@dataclass
class SessionReport:
    """What happened to one session, for diagnostics. Never holds addresses or ids."""

    when: str
    during_call: bool
    public_address: bool = False
    attempts: int = 0
    result: str = "pending"
    offered: dict[str, str] = field(default_factory=dict)
    answered: dict[str, str] = field(default_factory=dict)


class SessionManager:
    """Sets up the live sessions of one account."""

    def __init__(self, client: ComelitClient) -> None:
        self._client = client
        self._pending: dict[str, _Pending] = {}
        self._lock = asyncio.Lock()
        self.reports: deque[SessionReport] = deque(maxlen=10)

    def add_candidate(self, session_id: str, candidate: str) -> None:
        if pending := self._pending.get(session_id):
            now = asyncio.get_running_loop().time()
            pending.builder.add(candidate, now - pending.started)

    def close(self, session_id: str) -> None:
        self._pending.pop(session_id, None)

    async def negotiate(
        self, session_id: str, endpoint_id: str, offer: str, call_id: str | None = None
    ) -> str:
        """Return Comelit's answer to a viewer's offer."""
        loop = asyncio.get_running_loop()
        pending = _Pending(OfferBuilder(offer), loop.time())
        self._pending[session_id] = pending
        report = SessionReport(
            datetime.now(UTC).isoformat(timespec="seconds"),
            during_call=call_id is not None,
            offered=media_directions(offer),
        )
        self.reports.append(report)
        try:
            while not pending.builder.ready(loop.time() - pending.started):
                await asyncio.sleep(POLL)
                self._check_open(session_id)
            report.public_address = pending.builder.has_public
            if not pending.builder.candidates:
                raise NoNetworkPathError("The viewer has no usable network address")
            async with self._lock:
                answer = await self._send(session_id, endpoint_id, pending, call_id, report)
        except ComelitError as err:
            report.result = type(err).__name__
            raise
        finally:
            self.close(session_id)
        report.result = "ok"
        report.answered = media_directions(answer)
        return answer

    async def _send(
        self,
        session_id: str,
        endpoint_id: str,
        pending: _Pending,
        call_id: str | None,
        report: SessionReport,
    ) -> str:
        loop = asyncio.get_running_loop()
        sdp = pending.builder.build()
        while True:
            self._check_open(session_id)
            report.attempts += 1
            try:
                return await self._client.offer(endpoint_id, str(uuid.uuid4()), sdp, call_id)
            except ComelitError as err:
                if err.status is None or err.status < 500:
                    raise
                if not report.public_address:
                    raise NoNetworkPathError(
                        "Comelit refused the session: the viewer has no public address"
                    ) from err
                if loop.time() - pending.started + BUSY_RETRY_DELAY > BUSY_GIVE_UP:
                    raise IntercomBusyError("The intercom is busy") from err
                _LOGGER.debug("The intercom refused the session (HTTP %s), retrying", err.status)
            await asyncio.sleep(BUSY_RETRY_DELAY)

    def _check_open(self, session_id: str) -> None:
        if session_id not in self._pending:
            raise SessionClosedError("The viewer left")
