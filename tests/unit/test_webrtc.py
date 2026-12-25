"""Signalling: retries while busy, stops when the viewer leaves."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.comelit_cloud import webrtc
from custom_components.comelit_cloud.api import ComelitAuthError, ComelitError

from .test_sdp import HOST, MDNS, OFFER, PUBLIC


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(webrtc, "POLL", 0.001)
    monkeypatch.setattr(webrtc, "BUSY_RETRY_DELAY", 0.01)
    monkeypatch.setattr(webrtc, "BUSY_GIVE_UP", 0.08)
    monkeypatch.setattr("custom_components.comelit_cloud.sdp.QUIET_PERIOD", 0.01)
    monkeypatch.setattr("custom_components.comelit_cloud.sdp.LOCAL_ONLY_WAIT", 0.03)


def manager(*results):
    client = AsyncMock()
    client.offer.side_effect = results
    return webrtc.SessionManager(client), client


async def start(sessions, *candidates, call_id=None):
    task = asyncio.create_task(sessions.negotiate("s", "panel", OFFER, call_id))
    await asyncio.sleep(0)
    for candidate in candidates:
        sessions.add_candidate("s", candidate)
    return task


async def test_trickled_candidates_and_call_id_reach_comelit():
    sessions, client = manager("m=audio 9 x 8\r\na=sendrecv\r\n")
    assert "m=audio" in await (await start(sessions, MDNS, PUBLIC, call_id="7"))
    endpoint, _, sdp, call_id = client.offer.await_args.args
    assert (endpoint, call_id) == ("panel", "7")
    assert PUBLIC in sdp and ".local" not in sdp
    report = sessions.reports[-1]
    assert (report.result, report.answered, report.during_call) == (
        "ok",
        {"audio": "sendrecv"},
        True,
    )


async def test_retries_while_busy_with_a_new_session_id():
    busy = ComelitError("busy", 500)
    sessions, client = manager(busy, busy, "answer")
    assert await (await start(sessions, PUBLIC)) == "answer"
    ids = [call.args[1] for call in client.offer.await_args_list]
    assert len(set(ids)) == 3


async def test_gives_up_when_it_stays_busy():
    sessions, client = manager(*[ComelitError("busy", 500)] * 50)
    with pytest.raises(webrtc.IntercomBusyError):
        await (await start(sessions, PUBLIC))
    assert 1 < client.offer.await_count < 20


@pytest.mark.parametrize(
    "error", [ComelitAuthError("no"), ComelitError("offline"), ComelitError("bad", 404)]
)
async def test_other_errors_are_not_retried(error):
    sessions, client = manager(error)
    with pytest.raises(type(error)):
        await (await start(sessions, PUBLIC))
    assert client.offer.await_count == 1


async def test_reports_a_viewer_without_a_way_to_the_intercom():
    sessions, client = manager(ComelitError("refused", 500))
    with pytest.raises(webrtc.NoNetworkPathError):
        await (await start(sessions, MDNS))
    client.offer.assert_not_awaited()
    with pytest.raises(webrtc.NoNetworkPathError):
        await (await start(sessions, HOST))
    assert client.offer.await_count == 1


async def test_nothing_is_sent_when_the_viewer_leaves_first():
    sessions, client = manager("answer")
    task = await start(sessions)
    sessions.close("s")
    with pytest.raises(webrtc.SessionClosedError):
        await task
    client.offer.assert_not_awaited()
    sessions.add_candidate("s", PUBLIC)  # late candidate: ignored
