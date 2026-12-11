"""The "Cleaning ended" event entity."""

from __future__ import annotations

from deebot_client.events import PositionsEvent, RoomsEvent, StateEvent
from deebot_client.events.map import Position
from deebot_client.models import Room, State
from deebot_client.rs.map import PositionType

from custom_components.yeedi.event import CLEANING, YeediCleaningEvent
from custom_components.yeedi.map_data import YeediMapData

from .test_platforms import _ready

SQUARE = "0,0;1000,0;1000,1000;0,1000"


async def test_fires_when_a_cleaning_ends(hass, device, monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr("custom_components.yeedi.map_data.time.time", lambda: clock[0])
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("Kitchen", 2, SQUARE)]))
    entity = _ready(YeediCleaningEvent(device, data, CLEANING))
    await entity.async_added_to_hass()
    assert entity.event_types == ["finished", "stopped"]

    await device.events.emit(StateEvent(State.CLEANING))
    for i in range(30):
        clock[0] += 5
        await device.events.emit(PositionsEvent([Position(PositionType.DEEBOT, 100 + i, 100, 0)]))
    await device.events.emit(StateEvent(State.DOCKED))
    assert entity.state_attributes["event_type"] == "finished"
    assert entity.state_attributes["rooms"] == ["Kitchen"]
    assert entity.state_attributes["minutes"] == 2
    assert entity.state_attributes["end"].startswith("1970-01-01T00:")

    # Stopped away from the dock: "stopped".
    await device.events.emit(StateEvent(State.CLEANING))
    clock[0] += 120
    await device.events.emit(StateEvent(State.IDLE))
    assert entity.state_attributes["event_type"] == "stopped"
    data.stop()
