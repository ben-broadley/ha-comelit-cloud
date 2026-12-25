"""Doorbell event entity: ring / answered / missed_call."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ComelitConfigEntry
from .const import EVENT_TYPES, SIGNAL_DOORBELL
from .entity import hub_device_info

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the doorbell of an account."""
    if entry.runtime_data.doorbell is not None:
        async_add_entities([ComelitDoorbell(entry)])


class ComelitDoorbell(EventEntity):
    """Fires when somebody rings."""

    _attr_has_entity_name = True
    _attr_translation_key = "doorbell"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = EVENT_TYPES

    def __init__(self, entry: ComelitConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_doorbell"
        self._attr_device_info = hub_device_info(entry)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, f"{SIGNAL_DOORBELL}_{self._entry.entry_id}", self._handle
            )
        )

    @callback
    def _handle(self, evt: dict) -> None:
        extra = {k: evt[k] for k in ("endpoint_id", "call_id") if evt.get(k)}
        self._trigger_event(evt["event_type"], extra)
        self.async_write_ha_state()
