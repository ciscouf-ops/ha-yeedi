"""WebSocket command used by the yeedi map card."""

from __future__ import annotations

import json
from typing import Any

try:
    import probatio as vol
except ImportError:  # Home Assistant before probatio
    import voluptuous as vol  # type: ignore[no-redef]

from homeassistant.components import websocket_api
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import DOMAIN
from .map_data import YeediMapData, area_names as _area_names


def _find_map_data(hass: HomeAssistant, entity_id: str) -> YeediMapData | None:
    """Return the map data of the robot behind a yeedi vacuum entity."""
    entry = er.async_get(hass).async_get(entity_id)
    if (
        entry is None
        or entry.platform != DOMAIN
        or entry.config_entry_id is None
        or not entry.unique_id
    ):
        return None
    config_entry = hass.config_entries.async_get_entry(entry.config_entry_id)
    controller = getattr(config_entry, "runtime_data", None) if config_entry else None
    if controller is None:
        return None
    for did, map_data in controller.map_data.items():
        if entry.unique_id.startswith(f"{did}_"):
            return map_data
    return None


def _leave_out_unchanged(
    data: dict[str, Any], sent: dict[str, Any], trace_version: int
) -> None:
    """Leave out what the card got already: it keeps it from the last message.

    While the robot cleans, the map is sent again at every position. The outlines of
    the rooms, the walls and the no-mop zones rarely change: they go when they did.
    The trace only grows: its new points go, as ``trace_add``, and the whole of it
    when it started again or was thinned out.
    """
    shapes = json.dumps(
        [data["map_id"], data["rooms"], data["walls"], data["no_mop"]], default=str
    )
    if shapes == sent.get("shapes"):
        for key in ("rooms", "walls", "no_mop"):
            del data[key]
    sent["shapes"] = shapes
    trace = data.pop("trace")
    last = sent.get("trace")
    if last is not None and last[0] == trace_version and last[1] <= len(trace):
        if len(trace) > last[1]:
            data["trace_add"] = trace[last[1] :]
    else:
        data["trace"] = trace
    sent["trace"] = (trace_version, len(trace))


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the commands."""
    websocket_api.async_register_command(hass, ws_subscribe_map)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "yeedi/map/subscribe",
        vol.Required("entity_id"): cv.entity_id,
        # The card asks for it: an older card, still in a browser's cache, gets the
        # whole map every time.
        vol.Optional("partial", default=False): cv.boolean,
    }
)
@callback
def ws_subscribe_map(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send the map data now and every time it changes."""
    # The map is the plan of the home: only for a user allowed to see the vacuum.
    if not connection.user.permissions.check_entity(msg["entity_id"], POLICY_READ):
        raise Unauthorized(entity_id=msg["entity_id"])
    map_data = _find_map_data(hass, msg["entity_id"])
    if map_data is None:
        connection.send_error(
            msg["id"], websocket_api.ERR_NOT_FOUND, "Not a yeedi vacuum"
        )
        return

    entity_id = msg["entity_id"]
    partial = msg.get("partial", False)

    sent: dict[str, Any] = {"image_key": None}

    @callback
    def send() -> None:
        data = map_data.as_dict()
        # Floor and walls of the robot's map: a larger picture, sent when it changed.
        if data["image_key"] != sent["image_key"]:
            sent["image_key"] = data["image_key"]
            data["image"] = map_data.image
        map_id = str(data["map_id"]) if data.get("map_id") else None
        area_names = _area_names(hass, entity_id, map_id)
        for room in data["rooms"]:
            room["area_name"] = area_names.get(str(room["id"]))
        if partial:
            _leave_out_unchanged(data, sent, map_data.trace_version)
        connection.send_message(websocket_api.event_message(msg["id"], data))

    @callback
    def on_registry_update(event: Event) -> None:
        if event.data.get("entity_id") == entity_id:
            send()

    remove_listener = map_data.async_add_listener(send)
    remove_registry = hass.bus.async_listen(
        er.EVENT_ENTITY_REGISTRY_UPDATED, on_registry_update
    )

    @callback
    def unsubscribe() -> None:
        remove_listener()
        remove_registry()

    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
    send()
    map_data.want_image()
