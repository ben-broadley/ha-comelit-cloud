"""The whole integration in a real Home Assistant core; Comelit and Google are faked."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

import custom_components.comelit_cloud as integration
from custom_components.comelit_cloud import config_flow, doorbell
from custom_components.comelit_cloud.api import ComelitAuthError, ComelitError, Endpoint
from custom_components.comelit_cloud.const import DOMAIN
from custom_components.comelit_cloud.diagnostics import async_get_config_entry_diagnostics

from ..unit.test_sdp import MDNS, OFFER, PUBLIC

ENTRANCE = Endpoint("cam#1", "Entrance", ("RTCSessionController",), ("CAMERA",))
DESK = Endpoint("desk#1", "Desk", ("DoorbellEventSource", "RTCSessionController"), ("SWITCHBOARD",))
DOOR = Endpoint("door#1", "Front door", ("PowerController",), ("VIP_ACTUATOR",))
USER = {"email": "user@example.invalid", "password": "secret-password"}
CAMERA = "camera.comelit_intercom_doorbell"
BUTTON = "button.front_door_open"


@pytest.fixture(autouse=True)
async def _setup(hass, enable_custom_integrations):
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture
def cloud():
    client = AsyncMock()
    client.discover.return_value = [ENTRANCE, DESK, DOOR]
    client.offer.return_value = "v=0\r\nm=audio 9 x 8\r\na=sendrecv\r\n"
    push = AsyncMock()
    push.health = doorbell.PushHealth(connected=True)
    push.async_remove_issues = Mock()
    make = Mock(return_value=client)
    with (
        patch.object(integration, "ComelitClient", make),
        patch.object(config_flow, "ComelitClient", make),
        patch.object(integration, "DoorbellPush", Mock(return_value=push)),
    ):
        yield client, push


async def load(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=USER["email"], data=USER)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def ring(hass, entry, endpoint="desk#1", kind="ring"):
    async_dispatcher_send(
        hass,
        f"{DOMAIN}_doorbell_{entry.entry_id}",
        {"event_type": kind, "call_id": "42", "endpoint_id": endpoint},
    )


async def view(hass, hass_ws_client, entity_id):
    """What Home Assistant's player does; returns the last message."""
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {"type": "camera/webrtc/offer", "entity_id": entity_id, "offer": OFFER}
    )
    assert (await ws.receive_json())["success"]
    session = (await ws.receive_json())["event"]["session_id"]
    message = None
    for candidate in (MDNS, PUBLIC):
        await ws.send_json_auto_id(
            {
                "type": "camera/webrtc/candidate",
                "entity_id": entity_id,
                "session_id": session,
                "candidate": {"candidate": candidate, "sdpMid": "0", "sdpMLineIndex": 0},
            }
        )
    while message is None or message["type"] != "event":
        message = await ws.receive_json()
    return message["event"]


async def test_user_flow(hass, cloud):
    client, _ = cloud
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    for error, key in (
        (ComelitAuthError("no"), "invalid_auth"),
        (ComelitError("off"), "cannot_connect"),
    ):
        client.discover.side_effect = error
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], USER)
        assert flow["errors"] == {"base": key}
    client.discover.side_effect = None
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {**USER, "email": " User@Example.invalid "}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["result"].unique_id == USER["email"]
    client.release.assert_not_awaited()
    client.offer.assert_not_awaited()

    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    again = await hass.config_entries.flow.async_configure(again["flow_id"], USER)
    assert again["reason"] == "already_configured"


async def test_reauth(hass, cloud):
    entry = await load(hass)
    old = {"channel_id": "old", "client_id": "old", "fcm_credentials": {"token": "old"}}
    hass.config_entries.async_update_entry(entry, data={**entry.data, **old})
    flow = await entry.start_reauth_flow(hass)
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"password": "new"})
    assert flow["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    cloud[0].delete_channel.assert_any_await("old")  # a copied backup stops hearing the bell
    assert not any(entry.data.get(key) == value for key, value in old.items())


async def test_entities_and_unload(hass, cloud):
    client, push = cloud
    entry = await load(hass)
    assert entry.state is ConfigEntryState.LOADED
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {e.entity_id: e.disabled for e in entries} == {
        CAMERA: False,
        "camera.entrance": False,
        "camera.desk": True,  # viewing it may call a person
        BUTTON: False,
        "event.comelit_intercom_doorbell": False,
        "image.comelit_intercom_doorbell_snapshot": False,
        "binary_sensor.comelit_intercom_ringing": False,
        "binary_sensor.comelit_intercom_doorbell_push": False,
        "sensor.comelit_intercom_last_push": False,
        "sensor.comelit_intercom_push_channel_expires": False,
    }
    client.release.assert_not_awaited()
    client.offer.assert_not_awaited()
    await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)
    client.release.assert_awaited_once_with(DOOR)

    assert await hass.config_entries.async_unload(entry.entry_id)
    push.async_stop.assert_awaited_once()


async def test_viewing_joins_the_call_that_is_ringing(hass, cloud, hass_ws_client):
    client, _ = cloud
    entry = await load(hass)
    ring(hass, entry)
    await hass.async_block_till_done()
    assert hass.states.get("event.comelit_intercom_doorbell").attributes["event_type"] == "ring"
    event = await view(hass, hass_ws_client, CAMERA)
    assert event["type"] == "answer"
    endpoint, _, sdp, call_id = client.offer.await_args.args
    assert (endpoint, call_id) == ("desk#1", "42")
    assert PUBLIC in sdp and ".local" not in sdp

    ring(hass, entry, kind="answered")  # reported because we answered: stay in the call
    assert entry.runtime_data.call.current
    client.release.assert_not_awaited()


async def test_viewing_without_a_call_uses_the_entrance(hass, cloud, hass_ws_client):
    client, _ = cloud
    await load(hass)
    assert (await view(hass, hass_ws_client, CAMERA))["type"] == "answer"
    assert client.offer.await_args.args[0] == "cam#1"
    assert client.offer.await_args.args[3] is None


async def test_viewing_without_call_or_entrance_never_calls_the_desk(hass, cloud, hass_ws_client):
    client, _ = cloud
    client.discover.return_value = [DESK, DOOR]
    await load(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "camera/webrtc/offer", "entity_id": CAMERA, "offer": OFFER})
    messages = [await ws.receive_json() for _ in range(3)]
    assert messages[-1]["event"]["type"] == "error"
    assert "Nobody is ringing" in messages[-1]["event"]["message"]
    client.offer.assert_not_awaited()


async def test_client_configuration_and_still_image(hass, cloud, hass_ws_client, hass_client):
    client, _ = cloud
    await load(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "camera/webrtc/get_client_config", "entity_id": CAMERA})
    result = (await ws.receive_json())["result"]
    assert result["dataChannel"] == "data"
    assert (
        "stun:stun.cloud.comelitgroup.com:3478" in result["configuration"]["iceServers"][0]["urls"]
    )
    http = await hass_client()
    response = await http.get(f"/api/camera_proxy/{CAMERA}")
    assert response.status == 200 and response.content_type.startswith("image/")
    client.offer.assert_not_awaited()  # a thumbnail never wakes up the intercom
    card = await http.get("/comelit_cloud/comelit-cloud-card.js")
    assert "customElements.define" in await card.text()


async def test_microphone_button_when_core_supports_it(hass, cloud, hass_ws_client):
    from homeassistant.components import camera

    if not hasattr(camera, "CameraEntityCapabilities"):
        pytest.skip("needs Home Assistant 2026.11")
    await load(hass)
    entity = hass.data[camera.DATA_COMPONENT].get_entity(CAMERA)
    assert entity.camera_entity_capabilities.two_way_audio


async def test_doors_work_when_doorbell_events_cannot(hass, cloud):
    _, push = cloud
    push.async_start.side_effect = doorbell.NoMonitorError("unknown")
    entry = await load(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(BUTTON) and not hass.states.get(CAMERA)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (ComelitAuthError("no"), ConfigEntryState.SETUP_ERROR),
        (ComelitError("off"), ConfigEntryState.SETUP_RETRY),
        (ConnectionError("push"), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_push_failures_at_start(hass, cloud, error, state):
    _, push = cloud
    push.async_start.side_effect = error
    assert (await load(hass)).state is state


async def test_missing_door_is_reported_and_comes_back(hass, cloud, freezer):
    client, _ = cloud
    entry = await load(hass)
    client.discover.return_value = [ENTRANCE, DESK]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    issue = f"devices_missing_{entry.entry_id}"
    shown = ir.async_get(hass).async_get_issue(DOMAIN, issue).translation_placeholders["devices"]
    assert shown.startswith("`") and shown.endswith("`")
    assert hass.states.get(BUTTON).state == "unavailable"
    client.discover.return_value = [ENTRANCE, DESK, DOOR]
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(BUTTON).state != "unavailable"
    assert not ir.async_get(hass).async_get_issue(DOMAIN, issue)
    client.release.assert_not_awaited()


async def test_diagnostics_hold_nothing_personal(hass, cloud, hass_ws_client):
    _, push = cloud
    push.health.last_push = datetime(2026, 12, 7, tzinfo=UTC)
    entry = await load(hass)
    ring(hass, entry)
    await view(hass, hass_ws_client, CAMERA)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["sessions"][0]["answered"] == {"audio": "sendrecv"}
    assert result["call"]["endpoint_is_known"]
    text = str(result)
    for private in (*USER.values(), "desk#1", "Front door", "Entrance", "203.0.113", "42"):
        assert private not in text.replace(result["sessions"][0]["when"], "")
