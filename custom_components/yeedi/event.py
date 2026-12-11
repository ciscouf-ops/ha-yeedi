"""Event entity: a cleaning that just ended, finished on the dock or stopped elsewhere."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controller import YeediConfigEntry
from .entity import YeediDescriptionEntity
from .map_data import YeediMapData

CLEANING = EventEntityDescription(
    key="cleaning",
    translation_key="cleaning",
    event_types=["finished", "stopped"],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YeediConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one event entity per robot that has map data."""
    map_data = entry.runtime_data.map_data
    async_add_entities(
        YeediCleaningEvent(device, map_data[device.device_info["did"]], CLEANING)
        for device in entry.runtime_data.devices
        if device.device_info["did"] in map_data
    )


def _iso(timestamp: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(timestamp), UTC).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


class YeediCleaningEvent(YeediDescriptionEntity[YeediMapData], EventEntity):
    """Fires when a cleaning ends: "finished" (back on its dock) or "stopped".

    Its attributes say what the cleaning was (rooms in the order they were cleaned,
    minutes, m², start and end), as the "Last cleaning" sensor records it. Handy for a
    notification: trigger on this entity's state.
    """

    async def async_added_to_hass(self) -> None:
        """Follow the cleanings that end."""
        await super().async_added_to_hass()
        self.async_on_remove(self._capability.async_add_cleaning_listener(self._on_cleaning))

    @callback
    def _on_cleaning(self, cleaning: dict[str, Any]) -> None:
        result = cleaning.get("result")
        if result not in self.event_types:
            return
        self._trigger_event(
            result,
            {
                "rooms": cleaning.get("rooms") or [],
                "minutes": cleaning.get("minutes"),
                "area": cleaning.get("area"),
                "start": _iso(cleaning.get("start")),
                "end": _iso(cleaning.get("end")),
            },
        )
        self.async_write_ha_state()
