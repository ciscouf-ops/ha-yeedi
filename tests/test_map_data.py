"""Tests for the map data collected for the card."""

from __future__ import annotations

import asyncio

from deebot_client.events import (
    MapSetType,
    MapSubsetEvent,
    PositionsEvent,
    RoomsEvent,
    StateEvent,
)
from deebot_client.events.map import Position
from deebot_client.models import Room, State
from deebot_client.rs.map import PositionType

from custom_components.yeedi.map_data import YeediMapData, _close_outline, _parse_outline

SQUARE = "0,0;1000,0;1000,1000;0,1000"


def test_parse_outline() -> None:
    assert _parse_outline(SQUARE) == [[0, 0], [1000, 0], [1000, 1000], [0, 1000]]
    assert _parse_outline("") == []
    assert _parse_outline(None) == []
    assert _parse_outline("12.5, -3;4,5") == [[12.5, -3], [4, 5]]


async def test_rooms_and_outlines(hass, device) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()

    await device.events.emit(RoomsEvent("m1", [Room("Living Room", 2, SQUARE), Room("Default", 1, "")]))
    rooms = {r["id"]: r for r in data.as_dict()["rooms"]}
    assert rooms[2]["name"] == "Living Room"
    assert len(rooms[2]["outline"]) == 4
    assert rooms[1]["outline"] == []
    assert data.as_dict()["map_id"] == "m1"

    # An empty answer later must not erase a known outline (yeedi does that a lot).
    await device.events.emit(RoomsEvent("m1", [Room("Living Room", 2, ""), Room("Default", 1, "")]))
    assert len({r["id"]: r for r in data.as_dict()["rooms"]}[2]["outline"]) == 4

    # Outlines also arrive through MapSubsetEvent, rooms only.
    await device.events.emit(MapSubsetEvent(1, MapSetType.ROOMS, SQUARE, "Default"))
    await device.events.emit(MapSubsetEvent(9, MapSetType.VIRTUAL_WALLS, "0,0;500,0"))
    await device.events.emit(MapSubsetEvent(3, MapSetType.NO_MOP_ZONES, SQUARE))
    d = data.as_dict()
    rooms = {r["id"]: r for r in d["rooms"]}
    assert len(rooms[1]["outline"]) == 4
    assert 9 not in rooms
    assert d["walls"] == [{"id": 9, "points": [[0, 0], [500, 0]]}]
    assert d["no_mop"][0]["id"] == 3 and len(d["no_mop"][0]["points"]) == 4

    # A room that disappears from the robot's list is dropped.
    await device.events.emit(RoomsEvent("m1", [Room("Living Room", 2, SQUARE)]))
    assert [r["id"] for r in data.as_dict()["rooms"]] == [2]
    data.stop()


async def test_trace_follows_cleaning(hass, device) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()

    def pos(x, y, kind=PositionType.DEEBOT):
        return PositionsEvent([Position(kind, x, y, 0)])

    # Docked: the position is kept, the trace is not.
    await device.events.emit(StateEvent(State.DOCKED))
    await device.events.emit(pos(10, 10))
    await device.events.emit(pos(500, 500, PositionType.CHARGER))
    d = data.as_dict()
    assert d["robot"] == {"x": 10, "y": 10, "a": 0}
    assert d["dock"] == {"x": 500, "y": 500, "a": 0}
    assert d["trace"] == []

    # Cleaning: a new trace, points closer than 40 mm are skipped.
    await device.events.emit(StateEvent(State.CLEANING))
    await device.events.emit(pos(0, 0))
    await device.events.emit(pos(20, 20))
    await device.events.emit(pos(100, 0))
    assert data.as_dict()["trace"] == [[0, 0], [100, 0]]
    assert data.as_dict()["state"] == "cleaning"

    # Pause keeps the trace; a brand-new cleaning (from docked) starts another one.
    await device.events.emit(StateEvent(State.PAUSED))
    await device.events.emit(StateEvent(State.CLEANING))
    assert data.as_dict()["trace"] == [[0, 0], [100, 0]]
    await device.events.emit(StateEvent(State.DOCKED))
    await device.events.emit(StateEvent(State.CLEANING))
    assert data.as_dict()["trace"] == []
    data.stop()


async def test_outlines_requested_when_cleaning_starts(hass, device) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("Default", 1, "")]))
    await device.events.emit(StateEvent(State.CLEANING))
    await asyncio.sleep(0)  # let the refresh task start
    assert RoomsEvent in device.events.refreshed
    data.stop()


async def test_outlines_are_persisted(hass, device, hass_storage) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("Study", 4, SQUARE)]))
    await device.events.emit(PositionsEvent([Position(PositionType.CHARGER, 7, 8, 0)]))
    await data.async_stop()  # writes the pending save

    saved = hass_storage["yeedi.map_did123"]["data"]
    assert saved["map_id"] == "m1"
    assert saved["walls"] == [] and saved["no_mop"] == []
    assert saved["dock"] == {"x": 7, "y": 8, "a": 0}
    assert saved["rooms"][0]["id"] == 4 and len(saved["rooms"][0]["outline"]) == 4

    # A fresh instance (Home Assistant restart) starts from the saved outlines.
    again = YeediMapData(hass, device)
    await again.async_start()
    d = again.as_dict()
    assert d["dock"] == {"x": 7, "y": 8, "a": 0}
    assert [r["id"] for r in d["rooms"]] == [4]
    again.stop()


async def test_damaged_storage_starts_empty(hass, device, hass_storage) -> None:
    hass_storage["yeedi.map_did123"] = {"version": 1, "data": {"rooms": [{"id": "x"}, {"id": 3}]}}
    data = YeediMapData(hass, device)
    await data.async_start()
    assert [r["id"] for r in data.as_dict()["rooms"]] == [3]
    data.stop()


def test_listeners(hass, device) -> None:
    data = YeediMapData(hass, device)
    calls = []
    remove = data.async_add_listener(lambda: calls.append(1))
    data._notify()
    remove()
    data._notify()
    assert calls == [1]


# ---------------------------------------------------------------- progress

from custom_components.yeedi.map_data import _point_in_polygon, _polygon_area_m2  # noqa: E402

FAR_SQUARE = "5000,0;6000,0;6000,1000;5000,1000"  # a second room, 1 m² too


def test_geometry() -> None:
    square = _parse_outline(SQUARE)
    assert _point_in_polygon(500, 500, square)
    assert not _point_in_polygon(1500, 500, square)
    assert not _point_in_polygon(500, 500, square[:2])
    assert _polygon_area_m2(square) == 1.0
    assert _polygon_area_m2([]) == 0.0


async def test_progress_room_and_estimate(hass, device, monkeypatch) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("Living Room", 2, SQUARE), Room("Bedroom", 3, FAR_SQUARE)]))

    clock = [1000.0]
    monkeypatch.setattr("custom_components.yeedi.map_data.time.time", lambda: clock[0])

    def pos(x, y):
        return PositionsEvent([Position(PositionType.DEEBOT, x, y, 0)])

    assert data.estimate() is None
    data.set_plan([2, 3])
    await device.events.emit(StateEvent(State.CLEANING))
    await device.events.emit(pos(100, 100))
    p = data.estimate()
    assert p["room"] == "Living Room" and p["room_id"] == 2
    # Nothing learned yet: 1 m² rooms at the default rate are floored to 2 min each.
    assert p["remaining_minutes"] == 4 and p["planned"] == [2, 3]

    # Three minutes in the living room, one position every 5 s.
    for i in range(36):
        clock[0] += 5
        await device.events.emit(pos(100 + i, 100))
    p = data.estimate()
    assert p["room_id"] == 2 and p["elapsed_minutes"] == 3.0
    # The living room is over its estimate (1 min floor), the bedroom still 2 min.
    assert p["remaining_minutes"] == 3
    assert p["end"] == clock[0] + 3 * 60

    # Over to the bedroom, 2 minutes there.
    for i in range(24):
        clock[0] += 5
        await device.events.emit(pos(5500 + i, 500))
    assert data.estimate()["room"] == "Bedroom"

    # Back on the dock: durations learned (3 min and 2 min), order kept (not a full cleaning).
    await device.events.emit(StateEvent(State.RETURNING))
    await device.events.emit(StateEvent(State.DOCKED))
    assert data.estimate() is None
    assert data._durations == {2: 3.0, 3: 2.0}
    assert data._full_order == []
    saved = data._to_save()
    assert saved["durations"] == {"2": 3.0, "3": 2.0}

    # The cleaning is in the history, once (returning then docked), rooms in order.
    (last,) = data.history
    assert last["rooms"] == ["Living Room", "Bedroom"] and last["result"] == "finished"
    assert last["minutes"] == 5 and saved["history"] == [last]
    assert data.as_dict()["history"] == [last]

    # Next cleaning of the whole home: the learned minutes drive the estimate.
    data.set_plan(None)
    await device.events.emit(StateEvent(State.CLEANING))
    await device.events.emit(pos(100, 100))
    assert data.estimate()["remaining_minutes"] == 5  # 3 (living) + 2 (bedroom)
    data.stop()


async def test_zone_has_no_room_estimate(hass, device) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("Living Room", 2, SQUARE)]))
    data.set_plan([])
    await device.events.emit(StateEvent(State.CLEANING))
    p = data.estimate()
    assert p["remaining_minutes"] is None and p["end"] is None and p["planned"] == []
    data.stop()


async def test_zone_estimate_from_its_area(hass, device) -> None:
    """A zone the robot reports is estimated from its area (12 m² at 1.2 min/m²)."""
    from custom_components.yeedi.commands import CleanJobEvent

    data = YeediMapData(hass, device)
    await data.async_start()
    data.set_plan([])
    await device.events.emit(StateEvent(State.CLEANING))
    await device.events.emit(
        CleanJobEvent(active=True, kind="customArea", motion="working", zones=((0.0, 0.0, 4000.0, 3000.0),))
    )
    p = data.estimate()
    assert p["remaining_minutes"] == 14 and p["end"] is not None and p["planned"] == []
    assert 0 <= p["progress"] <= 99
    data.stop()


async def test_outlines_from_the_ecovacs_map_info(hass, device) -> None:
    """M16 Infinity: the outlines come in an Ecovacs-marked onMapInfo_V2 (MapInfoEvent)."""
    import base64
    import json
    import lzma

    from deebot_client.events.map import MapInfoEvent

    def info(sections: list) -> str:
        data = json.dumps(sections).encode()
        raw = lzma.compress(data, format=lzma.FORMAT_ALONE)
        return base64.b64encode(raw[:5] + len(data).to_bytes(4, "little") + raw[13:]).decode()

    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("", 2, ""), Room("", 5, "")]))
    outlines = info([["2", "2;0,0;1000,0;1000,1000;0,1000", "5;0,0;50,0;50,50"], ["5"]])
    await device.events.emit(MapInfoEvent(map_id="other", info=outlines))
    assert all(r["outline"] == [] for r in data.as_dict()["rooms"])  # not the current map
    await device.events.emit(MapInfoEvent(map_id="m1", info=outlines))
    rooms = {r["id"]: r for r in data.as_dict()["rooms"]}
    assert len(rooms[2]["outline"]) == 4
    assert len(rooms[5]["outline"]) == 3
    await device.events.emit(MapInfoEvent(map_id="m1", info="not base64"))  # ignored
    data.stop()



def _dense(corners: list[tuple[int, int]]) -> list[list[float]]:
    """An outline as yeedi robots send it: one point every 5 cm along the walls."""
    points: list[list[float]] = []
    for (x1, y1), (x2, y2) in zip(corners, corners[1:], strict=False):
        steps = max(abs(x2 - x1), abs(y2 - y1)) // 50
        for i in range(steps):
            points.append([float(x1 + (x2 - x1) * i // steps), float(y1 + (y2 - y1) * i // steps)])
    return points


def test_cut_outline_closed_with_a_right_angle() -> None:
    """A large room cut short by the robot (#5): a corner, not a diagonal."""
    cut = _dense([(0, 0), (1000, 0), (1000, 600), (450, 600)])
    closed = _close_outline(cut)
    assert closed == [*cut, [0.0, 600.0]]
    assert _close_outline(closed) == closed
    # Complete outlines, and outlines given by their corners, are left alone.
    whole = _dense([(0, 0), (1000, 0), (1000, 600), (0, 600), (0, 0)])
    assert _close_outline(whole) == whole
    corners = _parse_outline("0,0;1000,0;1000,600;300,600;300,900")
    assert _close_outline(corners) == corners


def test_cut_outline_left_alone_when_no_corner_fits() -> None:
    """When both corners would cross the room's own walls, nothing is made up."""
    # The lounge of issue #5, cut about halfway round.
    cut = _dense(
        [
            (-1100, 4900), (800, 4900), (800, 4950), (2000, 4950), (2000, 5150),
            (2400, 5150), (2400, 6150), (2050, 6150), (2050, 7050), (3300, 7050),
            (3300, 6750), (4300, 6750), (4300, 6350), (3300, 6350), (3300, 5950),
        ]
    )
    assert cut[-1] == [3300.0, 6000.0]
    assert _close_outline(cut) == cut


async def test_position_asked_only_when_the_robot_does_not_push_it(hass, device, monkeypatch) -> None:
    """Most models push onPos as they move: asking on top of it doubled the traffic."""
    import time
    from types import SimpleNamespace

    from custom_components.yeedi import map_data as module

    data = YeediMapData(hass, device)
    data._state = State.CLEANING
    rounds = []

    async def one_round(_delay) -> None:
        rounds.append(1)
        if len(rounds) == 1:
            # The robot pushed its position a moment ago: not asked next round.
            device.position_pushed_at = time.monotonic()
        else:
            data._state = State.DOCKED

    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=one_round))
    await data._poll_positions()
    monkeypatch.undo()
    # Asked in the first round, not in the second (pushed), one last time once docked.
    assert device.events.refreshed.count(PositionsEvent) == 2
