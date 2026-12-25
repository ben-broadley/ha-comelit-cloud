"""Diagnostics that are safe to attach to a public issue."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import ComelitConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ComelitConfigEntry
) -> dict[str, Any]:
    """Only what is listed here is included: no account, names, ids or addresses."""
    data = entry.runtime_data
    health = data.doorbell.health if data.doorbell else None
    call = data.call.current
    return {
        "devices": [
            {"categories": list(e.categories), "capabilities": list(e.capabilities)}
            for e in data.endpoints
        ],
        "doorbell": {
            "connected": health.connected,
            "check_ok": health.check_ok,
            "check_failures": health.check_failures,
            "last_push": health.last_push.isoformat() if health.last_push else None,
        }
        if health
        else None,
        "call": {
            "has_call_id": bool(call.call_id),
            "has_endpoint": bool(call.endpoint_id),
            "endpoint_is_known": any(e.id == call.endpoint_id for e in data.endpoints),
            "answered_here": call.ours,
        }
        if call
        else None,
        "sessions": [asdict(report) for report in data.sessions.reports],
    }
