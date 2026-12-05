"""Yeedi robot vacuums in Home Assistant, through the Yeedi cloud."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.typing import ConfigType

from . import websocket_api
from .const import CONF_SINGLE_MAP, DOMAIN
from .controller import YeediConfigEntry, YeediController, no_robot_issue_id

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.VACUUM,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_CARD_FILE = Path(__file__).parent / "www" / "yeedi-map-card.js"
_CARD_URL = "/yeedi_static/yeedi-map-card.js"


def _card_tag() -> str:
    """Version plus a fingerprint of the card file, so browsers reload it when it changes."""
    manifest = json.loads((Path(__file__).parent / "manifest.json").read_text())
    digest = hashlib.md5(_CARD_FILE.read_bytes()).hexdigest()[:8]  # noqa: S324
    return f"{manifest.get('version', '0')}-{digest}"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the map card and register its WebSocket command."""
    websocket_api.async_register(hass)
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(_CARD_URL, str(_CARD_FILE), True)]
        )
        tag = await hass.async_add_executor_job(_card_tag)
        # The tag in the URL makes browsers load the new card after an update.
        add_extra_js_url(hass, f"{_CARD_URL}?v={tag}")
    except Exception:  # never block the integration because of the card
        _LOGGER.exception("Could not register the yeedi map card")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: YeediConfigEntry) -> bool:
    """Set up a Yeedi account."""
    controller = YeediController(hass, entry)
    entry.async_on_unload(controller.teardown)
    await controller.initialize()
    entry.runtime_data = controller
    controller.reload_key = _reload_key(entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _forget_multi_map_entities(hass, controller)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    # Robots the model table does not know as single-map are found by asking them.
    entry.async_create_background_task(
        hass, controller.async_detect_single_map(), "yeedi_detect_single_map"
    )
    return True


def _forget_multi_map_entities(hass: HomeAssistant, controller: YeediController) -> None:
    """Remove the "several maps" switch and "active map" select of single-map robots.

    Earlier versions created them for every robot; on a robot that does not answer
    ``getMultiMapState`` they stayed unavailable. Such robots are known from the model
    table (yeedi vac max) or found by asking them (``async_detect_single_map``).
    """
    registry = er.async_get(hass)
    for device in controller.devices:
        map_caps = device.capabilities.map
        if map_caps is None or controller.has_multi_map(device):
            continue
        did = device.device_info["did"]
        for platform, key in (("switch", "multi_map"), ("select", "active_map")):
            entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{did}_{key}")
            if entity_id is not None:
                registry.async_remove(entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: YeediConfigEntry) -> bool:
    """Unload a Yeedi account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: YeediConfigEntry) -> None:
    """Forget the repair issue that belonged to this account."""
    ir.async_delete_issue(hass, DOMAIN, no_robot_issue_id(entry.entry_id))


def _reload_key(entry: YeediConfigEntry) -> tuple[Any, ...]:
    """What the entities are built from: the options and the single-map robots."""
    return (
        tuple(sorted(entry.options.items())),
        tuple(entry.data.get(CONF_SINGLE_MAP, ())),
    )


async def _async_options_updated(hass: HomeAssistant, entry: YeediConfigEntry) -> None:
    """Reload the entry when its options change (station on/off), or a robot is found
    to keep a single map.

    Not for the rest of its data: the account credentials are stored there each time
    the yeedi cloud renews them, and a reload then made every entity unavailable for a
    few seconds, every few days, for nothing.
    """
    controller = getattr(entry, "runtime_data", None)
    if controller is not None and getattr(controller, "reload_key", None) == _reload_key(entry):
        return
    await hass.config_entries.async_reload(entry.entry_id)
