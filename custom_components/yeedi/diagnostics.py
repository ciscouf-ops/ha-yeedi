"""Diagnostics for the yeedi integration (Settings → Devices → ⋮ → Download diagnostics)."""

from __future__ import annotations

from importlib import metadata
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCOUNT_CREDENTIALS,
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_SINGLE_MAP,
)
from .controller import YeediConfigEntry
from .robot_log import REDACT_KEYS

# Account and robot identifiers are personal: never in a file people attach to issues.
# The address of a self-hosted server can be a public one: only its kind is kept.
TO_REDACT = REDACT_KEYS | {
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_ACCOUNT_CREDENTIALS,
    CONF_OVERRIDE_REST_URL,
    CONF_OVERRIDE_MQTT_URL,
    CONF_SINGLE_MAP,  # robot identifiers
}


def _device_dump(device: Any, controller: Any) -> dict[str, Any]:
    info = dict(device.device_info)
    did = info.get("did")
    caps = device.capabilities
    map_data = controller.map_data.get(did)
    suction = controller.suction.get(did)
    return {
        "info": {k: info.get(k) for k in ("class", "deviceName", "nick", "model", "company", "did", "name")},
        "capabilities": {
            "device_type": str(getattr(caps, "device_type", None)),
            "fan_speed": [str(t) for t in caps.fan_speed.types] if caps.fan_speed else None,
            "water": _water_dump(caps.water.amount) if caps.water else None,
            "map": caps.map is not None,
            "clean_area": bool(caps.clean.action.area) if caps.clean else False,
        },
        "firmware": device.fw_version,
        "suction": {"current": suction.current, "options": suction.options} if suction else None,
        "map": _map_dump(
            map_data.as_dict(),
            getattr(map_data, "image_pieces", None),
            getattr(map_data, "image_pieces_expected", None),
        )
        if map_data
        else None,
        # What was sent to the robot and what it answered or pushed, most recent last.
        "exchanges": controller.robot_log.dump(did) if hasattr(controller, "robot_log") else None,
    }


def _installed(package: str) -> str | None:
    """The version of a package as installed (the manifest only says the lowest)."""
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def _water_dump(amount: Any) -> Any:
    """Levels on most models, a range on recent ones (M16 Infinity)."""
    if hasattr(amount, "types"):
        return [str(t) for t in amount.types]
    return {"min": getattr(amount, "min", None), "max": getattr(amount, "max", None)}


def _map_dump(
    data: dict[str, Any],
    image_pieces: int | None = None,
    image_pieces_expected: int | None = None,
) -> dict[str, Any]:
    """Keep the shape of the map data without the coordinates themselves."""
    return {
        "map_id": data.get("map_id"),
        "state": data.get("state"),
        "rooms": [
            {
                "id": r["id"],
                "name": r.get("name"),
                "outline_points": len(r.get("outline") or []),
                "cut_short": r.get("cut"),
                "rebuilt_from_map_image": r.get("rebuilt"),
            }
            for r in data.get("rooms", [])
        ],
        # Pieces of the map image received, of the ones the robot says it is made of,
        # and whether the card has a floor to draw (no: the image has no wall, it only
        # says where the robot went, as on the yeedi vac max).
        "map_image_pieces": image_pieces,
        "map_image_pieces_expected": image_pieces_expected,
        "map_image_for_the_card": data.get("image_key") is not None,
        "has_robot_position": data.get("robot") is not None,
        "has_dock_position": data.get("dock") is not None,
        "trace_points": len(data.get("trace") or []),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: YeediConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    controller = entry.runtime_data
    robot_log = getattr(controller, "robot_log", None)
    return {
        "deebot_client": await hass.async_add_executor_job(_installed, "deebot-client"),
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "server": {
            "self_hosted": bool(entry.data.get(CONF_OVERRIDE_REST_URL)),
            "mqtt": str(entry.data.get(CONF_OVERRIDE_MQTT_URL) or "").partition(":")[0]
            or None,
        },
        # Robots found to keep a single map (their identifiers are removed above).
        "single_map_robots": len(entry.data.get(CONF_SINGLE_MAP, [])),
        # What the two lists of robots of the account answered: how many robots,
        # which models, or the status of an answer without a list (issue #12).
        "account_device_lists": robot_log.device_lists() if robot_log else None,
        "robots": async_redact_data(
            [_device_dump(d, controller) for d in controller.devices], TO_REDACT
        ),
    }
