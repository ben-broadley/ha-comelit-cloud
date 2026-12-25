"""Comelit Cloud Intercom: doorbell, live video with two-way audio, and door release."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    EVENT_HOMEASSISTANT_STOP,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .api import ComelitAuthError, ComelitClient, ComelitError, Endpoint
from .call import CallTracker
from .const import (
    CARD_URL,
    CONF_CHANNEL_ID,
    DOMAIN,
    ISSUE_CHANNEL,
    ISSUE_DISCONNECTED,
    ISSUE_MISSING,
    MANUFACTURER,
    SIGNAL_DOORBELL,
)
from .doorbell import DoorbellPush, NoMonitorError
from .missing import MissingEndpoints
from .snapshot import async_delete_snapshot
from .webrtc import SessionManager

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.SENSOR,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class ComelitData:
    """Data owned by one config entry."""

    client: ComelitClient
    endpoints: list[Endpoint]
    sessions: SessionManager
    call: CallTracker = field(default_factory=CallTracker)
    doorbell: DoorbellPush | None = None
    hub_device_id: str | None = None


type ComelitConfigEntry = ConfigEntry[ComelitData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the dashboard card."""
    integration = await async_get_integration(hass, DOMAIN)
    path = Path(__file__).parent / "www" / "comelit-cloud-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(path), True)])
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ComelitConfigEntry) -> bool:
    """Set up an account."""
    client = _client(hass, entry)
    try:
        endpoints = await client.discover()
    except ComelitAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except ComelitError as err:
        raise ConfigEntryNotReady(str(err)) from err

    hub = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="Comelit Intercom",
        manufacturer=MANUFACTURER,
    )
    data = ComelitData(client, endpoints, SessionManager(client), hub_device_id=hub.id)
    entry.runtime_data = data

    doorbell = DoorbellPush(hass, entry, client, [endpoint.id for endpoint in endpoints])
    try:
        await doorbell.async_start()
    except NoMonitorError as err:
        # Doors and cameras still work without doorbell events.
        _LOGGER.warning("Doorbell events are not available for this account: %s", err)
    except ComelitAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except Exception as err:  # the push library raises many types of errors
        raise ConfigEntryNotReady(str(err) or type(err).__name__) from err
    else:
        data.doorbell = doorbell

    # Before the entities, so that they see the call when they handle the same event.
    @callback
    def track_call(event: dict) -> None:
        data.call.handle(event)

    unsub = async_dispatcher_connect(hass, f"{SIGNAL_DOORBELL}_{entry.entry_id}", track_call)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        unsub()
        await doorbell.async_stop()
        raise
    entry.async_on_unload(unsub)

    missing = MissingEndpoints(hass, entry, client)
    entry.async_on_unload(missing.async_stop)
    missing.async_start(endpoints)

    async def stop(event: Event) -> None:
        await doorbell.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ComelitConfigEntry) -> bool:
    """Unload an account."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and (doorbell := entry.runtime_data.doorbell):
        doorbell.async_remove_issues()
        await doorbell.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete our push channel from the cloud and the stored snapshot."""
    await async_delete_snapshot(hass, entry.entry_id)
    for kind in (ISSUE_CHANNEL, ISSUE_DISCONNECTED, ISSUE_MISSING):
        ir.async_delete_issue(hass, DOMAIN, f"{kind}_{entry.entry_id}")
    if not (channel_id := entry.data.get(CONF_CHANNEL_ID)):
        return
    try:
        await _client(hass, entry).delete_channel(channel_id)
    except ComelitError as err:
        _LOGGER.warning("Could not delete the Comelit push channel: %s", err)


def _client(hass: HomeAssistant, entry: ConfigEntry) -> ComelitClient:
    return ComelitClient(
        async_get_clientsession(hass), entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD]
    )
