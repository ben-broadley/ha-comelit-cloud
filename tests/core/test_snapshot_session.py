"""The doorbell downloads the picture through the guarded connector."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.comelit_cloud import doorbell
from custom_components.comelit_cloud.snapshot import PublicOnlyConnector


async def test_snapshot_download_uses_public_addresses_only(hass):
    used = []

    async def fetch(session, url, token):
        used.append((session.connector, session.closed))
        return b"\\xff\\xd8", "image/jpeg", {}

    push = SimpleNamespace(
        _hass=hass,
        _client=SimpleNamespace(access_token=AsyncMock(return_value="t")),
        _entry=SimpleNamespace(entry_id="e"),
    )
    with (
        patch.object(doorbell, "async_fetch_snapshot", fetch),
        patch.object(doorbell, "async_save_snapshot", AsyncMock()) as saved,
    ):
        await doorbell.DoorbellPush._handle_snapshot(push, {"snapshot_url": "https://s.example/x"})
    [(connector, closed)] = used
    assert isinstance(connector, PublicOnlyConnector) and not closed and connector.closed
    saved.assert_awaited_once()
