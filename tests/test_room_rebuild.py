"""Rebuilding a room the robot cut short, from the image of its map (#5)."""

from __future__ import annotations

import math

from custom_components.yeedi.commands import _cut_short
from custom_components.yeedi.room_rebuild import (
    _SIZE,
    _fill_polygon,
    _outer_border,
    build_grid,
    rebuild_rooms,
)


def rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


# A flat like the one of issue #5: a large L-shaped lounge around two smaller rooms,
# walls of 10 cm between the rooms.
LOUNGE = [[0, 0], [6000, 0], [6000, 1500], [2000, 1500], [2000, 4000], [0, 4000]]
KITCHEN = rect(2100, 1600, 3900, 2400)
BATH = rect(0, 4100, 2000, 1500)


def _grid(rooms: list[list[list[float]]], values: list[int]) -> bytearray:
    """Floor of each room with its value, walls (2) around the floor."""
    grid = bytearray(_SIZE * _SIZE)
    for polygon, value in zip(rooms, values, strict=True):
        mask = bytearray(_SIZE * _SIZE)
        _fill_polygon(mask, polygon)
        for i, inside in enumerate(mask):
            if inside:
                grid[i] = value
    for i, value in enumerate(bytes(grid)):
        if value:
            continue
        gx, gy = i % _SIZE, i // _SIZE
        if any(
            0 <= gx + dx < _SIZE and 0 <= gy + dy < _SIZE and grid[(gy + dy) * _SIZE + gx + dx] not in (0, 2)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        ):
            grid[i] = 2
    return grid


def _pieces(grid: bytearray) -> dict[int, bytes]:
    """The pieces the robot would send for this map (inverse of build_grid)."""
    pieces = {}
    for index in range(64):
        piece_x, piece_y = (index // 8) * 100, _SIZE - ((index % 8) + 1) * 100
        data = bytearray(10000)
        for j in range(10000):
            gx, gy = piece_x + j // 100, piece_y + 99 - j % 100
            data[j] = grid[gy * _SIZE + gx]
        if any(data):
            pieces[index] = bytes(data)
    return pieces


def _dense(polygon: list[list[float]], start: int = 0) -> list[list[float]]:
    """The outline as the robot sends it: a point every 5 cm along the walls."""
    points = []
    n = len(polygon)
    for k in range(n):
        (ax, ay), (bx, by) = polygon[(start + k) % n], polygon[(start + k + 1) % n]
        steps = int(max(abs(bx - ax), abs(by - ay)) // 50)
        points += [[ax + (bx - ax) * s / steps, ay + (by - ay) * s / steps] for s in range(steps)]
    return points


def _cut(points: list[list[float]], chars: int = 2048) -> list[list[float]]:
    """Cut the outline as yeedi robots do, at about 2048 characters of text."""
    kept, text = [], 0
    for x, y in points:
        text += len(f"{x:.0f},{y:.0f};")
        if text > chars:
            break
        kept.append([x, y])
    return kept


def _rebuild(grid, cut, complete):
    """rebuild_rooms on a whole grid: the rebuilt outline of room 3, or None."""
    return rebuild_rooms(_pieces(grid), {3: cut}, complete).get(3)


def _area(polygon: list[list[float]]) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=True))) / 2


def test_pieces_round_trip() -> None:
    grid = _grid([LOUNGE, KITCHEN, BATH], [1, 1, 3])
    assert build_grid(_pieces(grid)) == grid


def test_cut_lounge_is_rebuilt_from_the_map() -> None:
    grid = _grid([LOUNGE, KITCHEN, BATH], [1, 1, 1])
    for start in range(6):  # wherever the robot's outline starts (and so is cut)
        for polygon in (LOUNGE, LOUNGE[::-1]):  # and whichever way it turns
            cut = _cut(_dense(polygon, start=start))
            assert _cut_short(cut)
            outline = _rebuild(grid, cut, [KITCHEN, BATH])
            assert outline is not None, (start, polygon is LOUNGE)
            assert sorted(map(tuple, outline)) == sorted(map(tuple, LOUNGE))


def test_rooms_with_their_own_pixel_value() -> None:
    """Recent robots give each room its own value: the room stays within it."""
    grid = _grid([LOUNGE, KITCHEN, BATH], [7, 8, 9])
    # Even without the other rooms' outlines, the lounge does not run into them.
    outline = _rebuild(grid, _cut(_dense(LOUNGE, start=4)), [])
    assert outline is not None and math.isclose(_area(outline), _area(LOUNGE), rel_tol=0.01)


def test_unsure_rebuild_is_dropped() -> None:
    grid = _grid([LOUNGE, KITCHEN, BATH], [1, 1, 1])
    cut = _cut(_dense(LOUNGE, start=2))
    # Moved 30 cm away, the cut outline no longer runs along the floor: nothing.
    moved = [[x + 300, y + 300] for x, y in cut]
    assert _rebuild(grid, moved, [KITCHEN, BATH]) is None
    # No map at all: nothing.
    assert rebuild_rooms({}, {3: cut}, [KITCHEN, BATH]) == {}


def _doorway(grid: bytearray, x: float, y: float, width: float, height: float) -> None:
    """Floor through a wall (a doorway), given in mm like the rooms."""
    mask = bytearray(_SIZE * _SIZE)
    _fill_polygon(mask, rect(x, y, width, height))
    for i, inside in enumerate(mask):
        if inside:
            grid[i] = 1


def test_doorway_to_a_room_sent_whole() -> None:
    """A doorway to a room sent whole: that room is taken, the lounge stays itself."""
    grid = _grid([LOUNGE, KITCHEN, BATH], [1, 1, 1])
    _doorway(grid, 3000, 1500, 800, 100)  # lounge <-> kitchen, in the cut part
    outline = _rebuild(grid, _cut(_dense(LOUNGE, start=4)), [KITCHEN, BATH])
    assert outline is not None
    # The doorway's floor may join the lounge: 8 cm more at most.
    assert math.isclose(_area(outline), _area(LOUNGE), rel_tol=0.01)


def test_two_rooms_cut_short_and_a_doorway() -> None:
    """Two rooms cut short: each stays itself where an outline crosses the doorway,
    and nothing is rebuilt where no outline does (better than a wrong room)."""
    lounge = [[0, 0], [6000, 0], [6000, 1500], [2000, 1500], [2000, 4000], [0, 4000]]
    living = [[2100, 1600], [8000, 1600], [8000, 6000], [2100, 6000]]  # 20 m around
    grid = _grid([lounge, living], [1, 1])
    _doorway(grid, 2000, 2500, 100, 800)  # lounge <-> living room
    # The living room's outline crosses the doorway: both are rebuilt, apart.
    cut_lounge = _cut(_dense(lounge, start=4))  # stops before the doorway side
    cut_living = _cut(_dense(living, start=3))  # from (2100, 6000) down past the doorway
    rebuilt = rebuild_rooms(_pieces(grid), {3: cut_lounge, 4: cut_living}, [])
    assert set(rebuilt) == {3, 4}
    assert math.isclose(_area(rebuilt[3]), _area(lounge), rel_tol=0.02)
    assert math.isclose(_area(rebuilt[4]), _area(living), rel_tol=0.02)
    # Neither outline crosses it: the rooms would run into each other, so neither is.
    cut_living = _cut(_dense(living, start=0))  # from (2100, 1600) the other way round
    away = rebuild_rooms(_pieces(grid), {3: cut_lounge, 4: cut_living[: len(cut_living) // 3]}, [])
    assert 3 not in away or math.isclose(_area(away[3]), _area(lounge), rel_tol=0.02)


def test_outer_border_of_a_room_with_a_hole() -> None:
    """Furniture (no floor) inside a room does not make a hole in its outline."""
    region = {gy * _SIZE + gx for gx in range(10, 20) for gy in range(10, 20)} - {15 * _SIZE + 15}
    border = _outer_border(region)
    assert sorted(border) == [(10, 10), (10, 20), (20, 10), (20, 20)]


def _robot_piece(pixels: bytes) -> str:
    """A piece as the robot sends it: LZMA, with a 4-byte size (base64)."""
    import base64
    import lzma
    import struct

    alone = lzma.compress(pixels, format=lzma.FORMAT_ALONE)
    return base64.b64encode(alone[:5] + struct.pack("<I", len(pixels)) + alone[13:]).decode()


async def test_map_data_rebuilds_the_cut_room(hass) -> None:
    import zlib
    from unittest.mock import MagicMock

    from deebot_client.events import MajorMapEvent, MinorMapEvent, RoomsEvent
    from deebot_client.models import Room

    from custom_components.yeedi.map_data import YeediMapData
    from custom_components.yeedi.room_rebuild import NOT_IN_USE_CRC32

    from .conftest import FakeDevice

    caps = MagicMock()
    caps.map.minor.execute = lambda index, map_id: ("minor", index, map_id)
    device = FakeDevice(capabilities=caps)
    data = YeediMapData(hass, device)
    await data.async_start()

    text = lambda points: ";".join(f"{x:.0f},{y:.0f}" for x, y in points)  # noqa: E731
    cut = _cut(_dense(LOUNGE, start=2))
    rooms = [Room("Kitchen", 1, text(KITCHEN)), Room("Bathroom", 2, text(BATH)), Room("Lounge", 3, text(cut))]
    await device.events.emit(RoomsEvent("1", rooms))
    lounge = {r["id"]: r for r in data.as_dict()["rooms"]}[3]
    assert lounge["outline"][: len(cut)] == cut  # meanwhile: closed with a right angle
    assert MajorMapEvent in device.events.refreshed  # the map image is asked for

    pieces = _pieces(_grid([LOUNGE, KITCHEN, BATH], [1, 1, 1]))
    values = [zlib.crc32(pieces[i]) if i in pieces else NOT_IN_USE_CRC32 for i in range(64)]
    await device.events.emit(MajorMapEvent("1", values, requested=True))
    await hass.async_block_till_done()
    assert sorted(c[1] for c in device.commands) == sorted(pieces)
    for index, pixels in pieces.items():
        await device.events.emit(MinorMapEvent(index, _robot_piece(pixels)))
    await data._rebuild()
    lounge = {r["id"]: r for r in data.as_dict()["rooms"]}[3]
    assert sorted(map(tuple, lounge["outline"])) == sorted(map(tuple, LOUNGE))
    assert {r["id"]: r for r in data._to_save()["rooms"]}[3]["rebuilt_from"]

    # The robot sends the same cut outline at the next cleaning: the rebuilt one stays.
    await device.events.emit(RoomsEvent("1", rooms))
    assert sorted(map(tuple, {r["id"]: r for r in data.as_dict()["rooms"]}[3]["outline"])) == sorted(map(tuple, LOUNGE))
    # Another outline (the map was edited): the robot's own again, rebuilt later.
    rooms[2] = Room("Lounge", 3, text(_cut(_dense(LOUNGE, start=3))))
    await device.events.emit(RoomsEvent("1", rooms))
    assert {r["id"]: r for r in data.as_dict()["rooms"]}[3]["outline"] != LOUNGE
    data.stop()
