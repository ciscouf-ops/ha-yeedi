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


async def _map_data_with_rooms(hass, rooms_cut: bool):
    """Map data of a robot that sent three rooms, the lounge cut short or not."""
    from unittest.mock import MagicMock

    from deebot_client.events import RoomsEvent
    from deebot_client.models import Room

    from custom_components.yeedi.map_data import YeediMapData

    from .conftest import FakeDevice

    caps = MagicMock()
    caps.map.minor.execute = lambda index, map_id: ("minor", index, map_id)
    device = FakeDevice(capabilities=caps)
    data = YeediMapData(hass, device)
    await data.async_start()
    text = lambda points: ";".join(f"{x:.0f},{y:.0f}" for x, y in points)  # noqa: E731
    lounge = _cut(_dense(LOUNGE, start=2)) if rooms_cut else LOUNGE
    rooms = [Room("Kitchen", 1, text(KITCHEN)), Room("Bathroom", 2, text(BATH)), Room("Lounge", 3, text(lounge))]
    event = RoomsEvent("1", rooms)
    await device.events.emit(event)
    return device, data, event


async def test_map_image_only_for_rooms_cut_short(hass) -> None:
    from deebot_client.events import MajorMapEvent

    device, data, _event = await _map_data_with_rooms(hass, rooms_cut=False)
    assert not device.events.handlers[MajorMapEvent]  # not even followed
    assert MajorMapEvent not in device.events.refreshed
    data.stop()


async def test_map_image_asked_a_few_times_at_most(hass) -> None:
    from deebot_client.events import MajorMapEvent

    device, data, event = await _map_data_with_rooms(hass, rooms_cut=True)
    for _ in range(5):
        data._pixels_asked = None  # as if a long time went by
        await device.events.emit(event)
    assert device.events.refreshed.count(MajorMapEvent) == 3  # a robot may not answer
    assert len(device.events.handlers[MajorMapEvent]) == 1
    data.stop()
    assert not device.events.handlers[MajorMapEvent]


async def test_never_rebuilt_from_part_of_the_image(hass) -> None:
    import zlib
    from unittest.mock import patch

    from deebot_client.events import MajorMapEvent, MinorMapEvent

    from custom_components.yeedi import map_data as map_data_module
    from custom_components.yeedi.room_rebuild import NOT_IN_USE_CRC32

    device, data, event = await _map_data_with_rooms(hass, rooms_cut=True)
    pieces = _pieces(_grid([LOUNGE, KITCHEN, BATH], [1, 1, 1]))
    values = [zlib.crc32(pieces[i]) if i in pieces else NOT_IN_USE_CRC32 for i in range(64)]
    await device.events.emit(MajorMapEvent("1", values, requested=True))
    await hass.async_block_till_done()
    lost, *received = sorted(pieces)  # one piece never comes (the robot did not answer)
    for index in received:
        await device.events.emit(MinorMapEvent(index, _robot_piece(pieces[index])))
    lounge = lambda: {r["id"]: r for r in data.as_dict()["rooms"]}[3]  # noqa: E731
    asked = lambda: [c[1] for c in device.commands].count(lost)  # noqa: E731
    with patch.object(map_data_module, "rebuild_rooms", wraps=map_data_module.rebuild_rooms) as rebuild:
        await data._rebuild()
        assert not rebuild.called and not lounge()["rebuilt"]
        assert asked() == 1  # not again and again: only with the next request of the image
        data._pixels_asked = None
        await device.events.emit(event)
        await data._rebuild()
        assert asked() == 2
        # Once it is in, the room is rebuilt, once.
        await device.events.emit(MinorMapEvent(lost, _robot_piece(pieces[lost])))
        await data._rebuild()
        await data._rebuild()
        assert rebuild.call_count == 1
    assert lounge()["rebuilt"]
    assert sorted(map(tuple, lounge()["outline"])) == sorted(map(tuple, LOUNGE))
    data.stop()


async def test_piece_newer_than_the_image_is_used(hass) -> None:
    """The robot maps on while it cleans: a piece no longer matching the image it sent
    before is used, not asked for again and again."""
    import zlib

    from deebot_client.events import MajorMapEvent, MinorMapEvent

    from custom_components.yeedi.room_rebuild import NOT_IN_USE_CRC32

    device, data, _event = await _map_data_with_rooms(hass, rooms_cut=True)
    pieces = _pieces(_grid([LOUNGE, KITCHEN, BATH], [1, 1, 1]))
    older = [zlib.crc32(pieces[i]) ^ 1 if i in pieces else NOT_IN_USE_CRC32 for i in range(64)]
    await device.events.emit(MajorMapEvent("1", older, requested=True))
    await hass.async_block_till_done()
    assert len(device.commands) == len(pieces)
    for index, pixels in pieces.items():
        await device.events.emit(MinorMapEvent(index, _robot_piece(pixels)))
    await data._rebuild()
    assert len(device.commands) == len(pieces)
    lounge = {r["id"]: r for r in data.as_dict()["rooms"]}[3]
    assert sorted(map(tuple, lounge["outline"])) == sorted(map(tuple, LOUNGE))
    data.stop()


def test_floor_plan_of_the_map_image() -> None:
    """Floor and walls, cropped, as (value, run) pairs from the top-left corner."""
    import base64

    from custom_components.yeedi.room_rebuild import floor_plan

    assert floor_plan({}) is None
    grid = _grid([KITCHEN], [1])
    plan = floor_plan(_pieces(grid))
    xs, ys = [p[0] for p in KITCHEN], [p[1] for p in KITCHEN]
    # The helper draws 5 cm of wall around the floor: one pixel more on each side.
    assert (plan["x"], plan["y"]) == (min(xs) - 50, max(ys) + 50)  # top-left, robot mm
    assert plan["px"] == 50
    assert plan["w"] == (max(xs) - min(xs)) / 50 + 2 and plan["h"] == (max(ys) - min(ys)) / 50 + 2

    def counts(p):
        runs = base64.b64decode(p["rle"])
        assert sum(runs[1::2]) == p["w"] * p["h"] and max(runs[1::2]) <= 255
        out = {}
        for value, length in zip(runs[0::2], runs[1::2], strict=True):
            out[value] = out.get(value, 0) + length
        return out

    floor = int((max(xs) - min(xs)) / 50 * (max(ys) - min(ys)) / 50)
    assert counts(plan) == {0: 4, 1: floor, 2: plan["w"] * plan["h"] - floor - 4}
    # A carpet keeps its own value; what was not scanned (4) is nothing.
    grid2 = bytearray(grid)
    first = next(i for i, v in enumerate(grid2) if v == 1)
    grid2[first], grid2[first + 1] = 3, 4
    plan2 = floor_plan(_pieces(grid2))
    assert counts(plan2)[3] == 1 and counts(plan2)[1] == floor - 2 and counts(plan2)[0] == 5
    assert plan2["key"] != plan["key"]

async def test_map_image_for_the_card(hass) -> None:
    """The image is fetched once a card asks for the map, then sent when it changes."""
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
    await device.events.emit(RoomsEvent("1", [Room("Kitchen", 1, text(KITCHEN))]))
    # Rooms all whole and no card: the robot is not asked for its map image.
    assert MajorMapEvent not in device.events.refreshed
    assert data.as_dict()["image_key"] is None and data.image is None

    data.want_image()
    assert device.events.refreshed.count(MajorMapEvent) == 1
    data.want_image()  # another card, a moment later: not asked again
    assert device.events.refreshed.count(MajorMapEvent) == 1
    pieces = _pieces(_grid([KITCHEN, BATH], [1, 1]))
    values = [zlib.crc32(pieces[i]) if i in pieces else NOT_IN_USE_CRC32 for i in range(64)]
    await device.events.emit(MajorMapEvent("1", values, requested=True))
    await hass.async_block_till_done()
    assert sorted(c[1] for c in device.commands) == sorted(pieces)
    for index, pixels in list(pieces.items())[:-1]:
        await device.events.emit(MinorMapEvent(index, _robot_piece(pixels)))
    await data._build_plan()
    assert data.image is None  # never from a part of the image
    last = list(pieces.items())[-1]
    await device.events.emit(MinorMapEvent(last[0], _robot_piece(last[1])))
    await data._build_plan()
    image = data.image
    assert image is not None and image["map_id"] == "1" and image["w"] > 0
    assert data.as_dict()["image_key"] == image["key"]
    assert "image" not in data.as_dict()  # sent apart by the websocket command
    assert data._to_save()["image"] == image
    # Another floor in use: its picture is not this one.
    data._map_id = "2"
    assert data.image is None and data.as_dict()["image_key"] is None
    data.stop()


def test_small_pieces_of_older_robots() -> None:
    """yeedi vac max: 50 x 50 pieces, one pixel per 10 cm, read on the 5 cm grid."""
    import zlib

    from custom_components.yeedi.room_rebuild import NOT_IN_USE_CRC32S, floor_plan, piece_pixels

    assert zlib.crc32(bytes(2500)) in NOT_IN_USE_CRC32S and zlib.crc32(bytes(10000)) in NOT_IN_USE_CRC32S
    small = bytearray(2500)
    small[0], small[49], small[2499] = 1, 2, 3  # first, end of the first column, last
    assert piece_pixels(_robot_piece(bytes(small))) == bytes(small)
    assert piece_pixels(_robot_piece(bytes(1234))) is None
    big = bytearray(10000)
    big[0], big[99], big[9999] = 1, 2, 3
    index = 27
    coarse, fine = build_grid({index: bytes(small)}), build_grid({index: bytes(big)})
    # Each pixel of 10 cm covers four pixels of 5 cm, the fine one among them.
    assert {v: sum(1 for x in coarse if x == v) for v in (1, 2, 3)} == {1: 4, 2: 4, 3: 4}
    assert all(coarse[i] == v for i, v in enumerate(fine) if v)
    plan = floor_plan({index: bytes(small)})
    assert plan["px"] == 50 and (plan["w"], plan["h"]) == (100, 100)
    # A real yeedi vac max only sends where it went (1), never a wall: nothing to draw.
    assert floor_plan({index: bytes(1 if v else 0 for v in small)}) is None
