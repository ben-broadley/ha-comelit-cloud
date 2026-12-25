"""The phone alert never opens the door without a second confirmation."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

BLUEPRINT = Path("blueprints/automation/comelit_cloud/doorbell.yaml")
BELL = "event.bell"


@pytest.fixture
async def alert(hass):
    blueprint = Blueprint(
        load_yaml_dict(BLUEPRINT), expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
    inputs = {
        "doorbell": BELL,
        "camera": "camera.bell",
        "door": "button.door",
        "phone": "phone",
        "dashboard": "/intercom/0",
    }
    config = BlueprintInputs(blueprint, {"use_blueprint": {"path": "x.yaml", "input": inputs}})
    config.validate()
    config = config.async_substitute()
    for step in config["actions"]:  # a plain action instead of a registered phone
        if "device_id" in step:
            assert step.pop("device_id") == "phone"
            step.pop("domain"), step.pop("type")
            step["data"] = {k: step.pop(k) for k in ("title", "message", "data")}
            step["action"] = "notify.phone"
    notes = async_mock_service(hass, "notify", "phone")
    presses = async_mock_service(hass, "button", "press")
    hass.states.async_set(BELL, "unknown")
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()
    yield notes, presses
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)


async def settle():
    """Let the automation run on; it stays pending while it waits for a tap."""
    for _ in range(50):
        await asyncio.sleep(0)


async def ring(hass, kind="ring"):
    hass.states.async_set(BELL, dt_util.utcnow().isoformat(), {"event_type": kind})
    await settle()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await settle()


async def tap(hass, action):
    hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    await settle()


def action(note, title):
    return next(a["action"] for a in note.data["data"]["actions"] if a["title"] == title)


async def test_opens_only_after_both_taps(hass, alert):
    notes, presses = alert
    await ring(hass)
    assert notes[0].data["data"]["image"] == "/api/camera_proxy/camera.bell"
    await tap(hass, action(notes[0], "Open door"))
    assert len(notes) == 2 and not presses
    await tap(hass, action(notes[1], "Yes, open"))
    assert [p.data["entity_id"] for p in presses] == [["button.door"]]


async def test_cancel_other_calls_and_late_taps_do_nothing(hass, alert):
    notes, presses = alert
    await ring(hass)
    old_open = action(notes[0], "Open door")
    await tap(hass, old_open)
    old_confirm = action(notes[1], "Yes, open")
    await tap(hass, "COMELIT_CANCEL")
    await ring(hass)  # a new call: the buttons of the previous one are dead
    await tap(hass, old_confirm)
    await tap(hass, old_open)
    assert len(notes) == 3 and not presses
    await tap(hass, action(notes[2], "Open door"))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await settle()
    await tap(hass, action(notes[3], "Yes, open"))
    assert not presses


async def test_only_a_ring_sends_an_alert(hass, alert):
    notes, presses = alert
    for kind in ("answered", "missed_call"):
        await ring(hass, kind)
    assert not notes and not presses
