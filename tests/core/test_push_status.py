"""The push status is right within seconds of a start, not after the first full minute."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.comelit_cloud import doorbell
from custom_components.comelit_cloud.const import DOMAIN


async def test_connection_is_seen_soon_after_start(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    listener = Mock(connected=False, gave_up=False, async_stop=AsyncMock())
    listener.async_start = AsyncMock(return_value="token")
    with (
        patch.object(doorbell, "FcmListener", return_value=listener),
        patch.object(doorbell, "async_ensure_channel", AsyncMock(return_value=None)),
    ):
        push = doorbell.DoorbellPush(hass, entry, Mock(), [])
        await push.async_start()
    assert not push.health.connected
    listener.connected = True
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await hass.async_block_till_done()
    assert push.health.connected
    await push.async_stop()  # the test core fails on timers that are left behind
