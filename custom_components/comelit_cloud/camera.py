"""Cameras: live video and two-way audio over WebRTC, with the last caller as still image.

- ComelitCallCamera: the doorbell. During a ring it joins that call, whatever entrance it
  comes from; otherwise it shows the entrance camera if the account has one.
- ComelitCamera: one per device that can be viewed at any time.

A still image never starts a session: every session wakes up the intercom.
"""

from __future__ import annotations

from homeassistant.components import camera as camera_component
from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    WebRTCAnswer,
    WebRTCClientConfiguration,
    WebRTCSendMessage,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from webrtc_models import RTCConfiguration, RTCIceCandidateInit, RTCIceServer

from . import ComelitConfigEntry
from .api import ComelitAuthError, ComelitError, Endpoint
from .const import DOMAIN, MANUFACTURER, SIGNAL_SNAPSHOT, STUN_SERVERS
from .entity import ComelitEntity, endpoint_unique_id, hub_device_info
from .snapshot import async_load_snapshot, placeholder_image
from .webrtc import IntercomBusyError, NoNetworkPathError, SessionClosedError

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the cameras of an account."""
    entities: list[Camera] = [
        ComelitCamera(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.camera
    ]
    if entry.runtime_data.doorbell is not None:
        entities.append(ComelitCallCamera(entry))
    async_add_entities(entities)


class ComelitLiveCamera(Camera):
    """Shared WebRTC handling."""

    _attr_has_entity_name = True
    _attr_brand = MANUFACTURER
    _attr_supported_features = CameraEntityFeature.STREAM
    _entry: ComelitConfigEntry

    def __init__(self) -> None:
        super().__init__()
        # Home Assistant 2026.11 and later: shows the microphone button in its own player.
        if capabilities := getattr(camera_component, "CameraEntityCapabilities", None):
            self._attr_camera_entity_capabilities = capabilities(two_way_audio=True)

    def _target(self) -> tuple[str, str | None]:
        """The endpoint to connect to, and the id of the call to join if there is one."""
        raise NotImplementedError

    @callback
    def _async_get_webrtc_client_configuration(self) -> WebRTCClientConfiguration:
        return WebRTCClientConfiguration(
            configuration=RTCConfiguration(ice_servers=[RTCIceServer(urls=list(STUN_SERVERS))]),
            data_channel="data",
        )

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage
    ) -> None:
        """Connect a viewer to the intercom."""
        data = self._entry.runtime_data
        endpoint_id, call_id = self._target()
        if (call := data.call.current) and call_id is not None:
            call.ours = True
        try:
            answer = await data.sessions.negotiate(session_id, endpoint_id, offer_sdp, call_id)
        except SessionClosedError:
            return
        except ComelitAuthError as err:
            self._entry.async_start_reauth(self.hass)
            raise _error("auth_failed") from err
        except IntercomBusyError as err:
            raise _error("intercom_busy") from err
        except NoNetworkPathError as err:
            raise _error("no_network_path") from err
        except (ComelitError, ValueError) as err:
            raise _error("live_view_failed") from err
        send_message(WebRTCAnswer(answer))

    async def async_on_webrtc_candidate(
        self, session_id: str, candidate: RTCIceCandidateInit
    ) -> None:
        """Collect a network address of the viewer."""
        self._entry.runtime_data.sessions.add_candidate(session_id, candidate.candidate)

    @callback
    def close_webrtc_session(self, session_id: str) -> None:
        """The viewer left; its browser ends the connection with the intercom itself."""
        self._entry.runtime_data.sessions.close(session_id)


class ComelitCamera(ComelitEntity, ComelitLiveCamera):
    """A device that can be viewed at any time."""

    _attr_name = None

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        ComelitLiveCamera.__init__(self)
        ComelitEntity.__init__(self, entry, endpoint)
        self._attr_unique_id = endpoint_unique_id(entry, endpoint.id, "camera")
        # Viewing something that is not a camera, like a concierge desk, may call a person.
        self._attr_entity_registry_enabled_default = endpoint.entrance

    def _target(self) -> tuple[str, str | None]:
        call = self._entry.runtime_data.call.current
        joins = call is not None and call.call_id and call.endpoint_id == self.endpoint.id
        return self.endpoint.id, call.call_id if call and joins else None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        return placeholder_image()[0]


class ComelitCallCamera(ComelitLiveCamera):
    """The doorbell: joins the call that is ringing."""

    _attr_translation_key = "doorbell"

    def __init__(self, entry: ComelitConfigEntry) -> None:
        super().__init__()
        self._entry = entry
        self._image: bytes | None = None
        self._attr_unique_id = f"{entry.entry_id}_doorbell_camera"
        self._attr_device_info = hub_device_info(entry)

    def _target(self) -> tuple[str, str | None]:
        data = self._entry.runtime_data
        entrance = next((e.id for e in data.endpoints if e.camera and e.entrance), None)
        if (call := data.call.current) and (endpoint_id := call.endpoint_id or entrance):
            return endpoint_id, call.call_id or None
        if entrance is None:
            raise _error("nobody_ringing")
        return entrance, None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if stored := await async_load_snapshot(self.hass, self._entry.entry_id):
            self._image = stored[0]
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, f"{SIGNAL_SNAPSHOT}_{self._entry.entry_id}", self._on_snapshot
            )
        )

    @callback
    def _on_snapshot(self, payload: dict) -> None:
        self._image = payload["image"]
        # lets a dashboard tell this caller's picture from the previous one
        self._attr_extra_state_attributes = {"call_id": payload.get("call_id")}
        self.async_write_ha_state()

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        return self._image or placeholder_image()[0]


def _error(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)
