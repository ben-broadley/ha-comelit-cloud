"""The phone alert never opens the door without a second confirmation."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

BLUEPRINT = Path("blueprints/automation/comelit_cloud/doorbell.yaml")
BELL = "event.bell"
IMAGE = "image.bell"


def replace_phone(node, phone):
    """Use a plain action instead of a registered phone."""
    if isinstance(node, list):
        for item in node:
            replace_phone(item, phone)
    elif isinstance(node, dict):
        if "device_id" in node:
            assert node.pop("device_id") == phone
            node.pop("domain"), node.pop("type")
            node["data"] = {k: node.pop(k) for k in ("title", "message", "data")}
            node["action"] = "notify.phone"
        for value in list(node.values()):
            replace_phone(value, phone)


@pytest.fixture
def phone_info():
    """What the phone's app reported: (manufacturer, OS version)."""
    return ("Apple", "18.1")


@pytest.fixture
async def alert(hass, request, phone_info):
    blueprint = Blueprint(
        load_yaml_dict(BLUEPRINT), expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
    entry = MockConfigEntry(domain="mobile_app")
    entry.add_to_hass(hass)
    phone = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("mobile_app", "phone")},
        manufacturer=phone_info[0],
        sw_version=phone_info[1],
    )
    inputs = {
        "doorbell": BELL,
        "picture": IMAGE,
        "confirm": getattr(request, "param", True),
        "door": "button.door",
        "phone": phone.id,
        "dashboard": "/intercom/0",
    }
    config = BlueprintInputs(blueprint, {"use_blueprint": {"path": "x.yaml", "input": inputs}})
    config.validate()
    config = config.async_substitute()
    replace_phone(config["actions"], phone.id)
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


async def ring(hass, kind="ring", call_id="42"):
    attrs = {"event_type": kind, "call_id": call_id}
    hass.states.async_set(BELL, dt_util.utcnow().isoformat(), attrs)
    await settle()


async def tap(hass, action):
    hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    await settle()


def action(note, title):
    return next(a["action"] for a in note.data["data"]["actions"] if a["title"] == title)


async def test_opens_only_after_both_taps(hass, alert):
    notes, presses = alert
    await ring(hass)
    assert "image" not in notes[0].data["data"]
    await tap(hass, action(notes[0], "Open door"))
    assert len(notes) == 2 and not presses
    await tap(hass, action(notes[1], "Yes"))
    assert [p.data["entity_id"] for p in presses] == [["button.door"]]
    assert notes[2].data["title"] == "Open door: sent"


async def test_cancel_other_calls_and_late_taps_do_nothing(hass, alert):
    notes, presses = alert
    await ring(hass)
    old_open = action(notes[0], "Open door")
    await tap(hass, old_open)
    old_confirm = action(notes[1], "Yes")
    await tap(hass, "COMELIT_CANCEL")
    await ring(hass)  # a new call: the buttons of the previous one are dead
    await tap(hass, old_confirm)
    await tap(hass, old_open)
    assert len(notes) == 3 and not presses
    await tap(hass, action(notes[2], "Open door"))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await settle()
    await tap(hass, action(notes[3], "Yes"))
    assert not presses


async def test_only_a_ring_sends_an_alert(hass, alert):
    notes, presses = alert
    for kind in ("answered", "missed_call"):
        await ring(hass, kind)
    assert not notes and not presses


@pytest.mark.parametrize("alert", [False], indirect=True)
async def test_one_tap_needs_an_unlocked_phone(hass, alert):
    notes, presses = alert
    await ring(hass)
    button = next(a for a in notes[0].data["data"]["actions"] if a["title"] == "Open door")
    assert button["authenticationRequired"] is True
    assert not presses
    await tap(hass, button["action"])
    assert len(presses) == 1
    await tap(hass, button["action"])  # a second tap does nothing
    assert len(presses) == 1


async def test_picture_of_this_call_is_added_silently(hass, alert):
    notes, presses = alert
    old = dt_util.utcnow() - timedelta(hours=1)
    hass.states.async_set(IMAGE, old.isoformat())
    await ring(hass)
    assert len(notes) == 1  # never the previous caller
    hass.states.async_set(IMAGE, dt_util.utcnow().isoformat(), {"call_id": "41"})
    await settle()
    assert len(notes) == 1  # not even when that picture arrives late
    hass.states.async_set(IMAGE, dt_util.utcnow().isoformat(), {"call_id": "42"})
    await settle()
    data = notes[1].data["data"]
    assert data["image"] == f"/api/image_proxy/{IMAGE}"
    assert data["tag"] == notes[0].data["data"]["tag"]
    assert data["push"] == {"interruption-level": "passive", "sound": "none"}
    await tap(hass, action(notes[1], "Open door"))  # the button still works
    assert notes[2].data["title"] == "Open door?" and not presses


@pytest.mark.parametrize(
    ("phone_info", "opens"),
    [
        (("Apple", "18.1"), True),
        (("Google", "31"), True),
        (("samsung", "30"), False),
        ((None, None), False),
    ],
)
async def test_a_phone_that_cannot_lock_the_button_gets_the_page_instead(hass, alert, opens):
    notes, presses = alert
    await ring(hass)
    button = next(a for a in notes[0].data["data"]["actions"] if a["title"] == "Open door")
    if opens:
        assert button["action"].startswith("COMELIT_OPEN_")
        assert button["authenticationRequired"] is True
    else:
        assert button == {"action": "URI", "title": "Open door", "uri": "/intercom/0"}
    assert not presses
