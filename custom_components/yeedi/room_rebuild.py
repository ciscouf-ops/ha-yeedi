"""Rebuild the outline of a room the robot cut short, from the image of its map (#5).

Yeedi robots cut the text of a room's outline at about 2048 characters: a large room
stops halfway. When a right angle cannot close it (``map_data._close_outline``), the
robot's map image says where its floor is. The image comes in 64 pieces of 100 x 100
pixels (``getMajorMap`` / ``getMinorMap``), one pixel per 5 cm, or on older robots
(yeedi vac max: ``pieceWidth: 50``, ``pixel: 100``) of 50 x 50 pixels of 10 cm, read
here on the same 5 cm grid, each pixel as four. Read as deebot-client reads
them (``src/map/background_image.rs``): 0 nothing, 1 floor, 2 wall, 3 carpet, 4 not
scanned, 5 possible obstacle, 6 and more the floor of one room on recent robots.

The room is the floor connected to its cut outline that no other room covers. Its
border, traced along the pixels, is the outline the robot would have sent: its own
outlines follow the same 5 cm grid. The result is kept only if it runs along the part
of the outline the robot did send.

Pure functions, no Home Assistant: run in an executor.
"""

from __future__ import annotations

import base64
from collections import deque
from itertools import groupby
import math
from typing import Any
import zlib

from deebot_client.rs.util import decompress_base64_data

NOT_IN_USE_CRC32 = 1295764014  # crc32 of an empty piece (deebot-client)
# The same for the 50 x 50 pieces of the older robots (crc32 of 2500 zeros).
NOT_IN_USE_CRC32S = frozenset({NOT_IN_USE_CRC32, 3914697721})
_PIECE = 100
_SMALL = 50  # side of a piece on the robots whose pixel is 10 cm
_SIZE = 8 * _PIECE  # pixels per side of the whole map
_OFFSET = _SIZE // 2
_PX_MM = 50  # mm per pixel
_FLOOR = frozenset({1, 3, 5})  # and every value from 6 (a room's floor)
_ROOM_VALUES = 6  # first value of the room-indexed floor of recent robots
_MAX_REGION = 120_000  # pixels (300 m²): more is a leak, not a room
_NEAR_MM = 100  # a point of the cut outline this close to the border is on it
_MIN_ON_BORDER = 0.8  # share of the cut outline that must run along the border


def piece_pixels(value: str) -> bytes | None:
    """Pixels of one piece (``getMinorMap`` ``pieceValue``), or None if unreadable."""
    try:
        pixels = decompress_base64_data(value)
    except (ValueError, TypeError):
        return None
    return bytes(pixels) if len(pixels) in (_PIECE * _PIECE, _SMALL * _SMALL) else None


def build_grid(pieces: dict[int, bytes]) -> bytearray:
    """The whole map, ``grid[gy * 800 + gx]``, from its pieces (as deebot-client does).

    Pieces go from bottom-left to top-right, column by column; the pixels of a piece
    from top-left to bottom-right, row by row, turned a quarter to the left.
    """
    grid = bytearray(_SIZE * _SIZE)
    for index, pixels in pieces.items():
        if not 0 <= index < 64:
            continue
        piece_x = (index // 8) * _PIECE
        piece_y = _SIZE - ((index % 8) + 1) * _PIECE
        if len(pixels) == _SMALL * _SMALL:
            # A pixel of 10 cm: the four pixels of 5 cm it covers.
            for j, value in enumerate(pixels):
                if value:
                    gx = piece_x + 2 * (j // _SMALL)
                    gy = piece_y + _PIECE - 2 - 2 * (j % _SMALL)
                    for at in (gy * _SIZE + gx, (gy + 1) * _SIZE + gx):
                        grid[at] = grid[at + 1] = value
            continue
        if len(pixels) != _PIECE * _PIECE:
            continue
        for j, value in enumerate(pixels):
            if value:
                gx = piece_x + j // _PIECE
                gy = piece_y + _PIECE - 1 - j % _PIECE
                grid[gy * _SIZE + gx] = value
    return grid


# What the card draws of the map image: 0 nothing, 1 floor, 2 wall, 3 carpet.
_PLAN_CLASS = bytes(
    2 if v == 2 else 3 if v == 3 else 1 if (v in (1, 5) or v >= _ROOM_VALUES) else 0
    for v in range(256)
)


def floor_plan(pieces: dict[int, bytes]) -> dict[str, Any] | None:
    """Floor and walls of the map image, for the background of the card.

    None if the image is empty or has no wall (see below).

    Cropped to what the robot has mapped. ``x``, ``y``: top-left corner in robot
    millimetres, ``w`` x ``h`` pixels of ``px`` mm, row by row from the top. ``rle``:
    base64 of (value, run length) byte pairs, values 0 nothing, 1 floor, 2 wall,
    3 carpet. ``key`` changes with the picture.
    """
    grid = build_grid(pieces).translate(_PLAN_CLASS)
    rows = [grid[gy * _SIZE : (gy + 1) * _SIZE] for gy in range(_SIZE)]
    used = [gy for gy, row in enumerate(rows) if row.strip(b"\0")]
    if not used:
        return None
    top, bottom = used[0], used[-1]
    left = min(_SIZE - len(rows[gy].lstrip(b"\0")) for gy in used)
    right = max(len(rows[gy].rstrip(b"\0")) for gy in used)  # one past the last pixel
    cropped = b"".join(rows[gy][left:right] for gy in range(top, bottom + 1))
    if 2 not in cropped:
        # No wall in it: the image of the older robots (yeedi vac max) only says where
        # the robot went during its last cleaning. Not a plan of the home.
        return None
    runs = bytearray()
    for value, group in groupby(cropped):
        length = sum(1 for _ in group)
        while length > 0:
            runs += bytes((value, min(length, 255)))
            length -= 255
    x, y = _to_mm(left, top)
    return {
        "x": x,
        "y": y,
        "w": right - left,
        "h": bottom - top + 1,
        "px": _PX_MM,
        "rle": base64.b64encode(bytes(runs)).decode(),
        "key": f"{zlib.crc32(cropped):08x}-{left}-{top}-{right - left}",
    }


def _is_floor(value: int) -> bool:
    return value in _FLOOR or value >= _ROOM_VALUES


def _to_px(x: float, y: float) -> tuple[float, float]:
    """Robot millimetres to grid units (pixel corners are whole numbers)."""
    return x / _PX_MM + _OFFSET, -y / _PX_MM + _OFFSET


def _to_mm(gx: float, gy: float) -> list[float]:
    return [float((gx - _OFFSET) * _PX_MM), float(-(gy - _OFFSET) * _PX_MM)]


def _fill_polygon(mask: bytearray, polygon: list[list[float]]) -> None:
    """Mark the pixels whose centre is inside the polygon (given in mm)."""
    if len(polygon) < 3:
        return
    points = [_to_px(x, y) for x, y in polygon]
    ys = [p[1] for p in points]
    top, bottom = max(0, math.floor(min(ys))), min(_SIZE - 1, math.ceil(max(ys)))
    edges = list(zip(points, points[1:] + points[:1], strict=True))
    for gy in range(top, bottom + 1):
        cy = gy + 0.5
        crossings = sorted(
            x1 + (cy - y1) * (x2 - x1) / (y2 - y1)
            for (x1, y1), (x2, y2) in edges
            if (y1 > cy) != (y2 > cy)
        )
        for start, end in zip(crossings[::2], crossings[1::2], strict=False):
            first = max(0, math.ceil(start - 0.5))
            last = min(_SIZE - 1, math.floor(end - 0.5))
            for gx in range(first, last + 1):
                mask[gy * _SIZE + gx] = 1


def _corner(point: list[float]) -> tuple[int, int]:
    """The pixel corner nearest to a point in mm (outlines run along pixel sides)."""
    px, py = _to_px(*point)
    return round(px), round(py)


class _Fences:
    """Pixel sides the floor cannot be crossed through: the outlines of the rooms.

    The robot's outline of a room runs along its walls and across its doorways, where
    its floor meets the floor of the next room: the floor of a room cut short does
    not run into another room through a doorway its outline, or the other's, crosses.
    """

    def __init__(self) -> None:
        self.right = bytearray(_SIZE * _SIZE)  # side between pixel i and i + 1
        self.down = bytearray(_SIZE * _SIZE)  # side between pixel i and i + 800

    def add(self, points: list[list[float]], *, closed: bool) -> None:
        corners = [_corner(p) for p in points]
        if closed and corners:
            corners.append(corners[0])
        for (ax, ay), (bx, by) in zip(corners, corners[1:], strict=False):
            if ax != bx and ay != by:  # not along the pixels: go across, then down
                self._side(ax, ay, bx, ay)
                self._side(bx, ay, bx, by)
            else:
                self._side(ax, ay, bx, by)

    def _side(self, ax: int, ay: int, bx: int, by: int) -> None:
        if ay == by and 1 <= ay < _SIZE:
            for gx in range(max(0, min(ax, bx)), min(_SIZE, max(ax, bx))):
                self.down[(ay - 1) * _SIZE + gx] = 1
        elif ax == bx and 1 <= ax < _SIZE:
            for gy in range(max(0, min(ay, by)), min(_SIZE, max(ay, by))):
                self.right[gy * _SIZE + ax - 1] = 1


def _inside_pixels(raw: list[list[float]]) -> set[int]:
    """The pixels just inside a room along the outline the robot sent.

    Which side is inside comes from the turn of the outline (closed by a straight
    line where it was cut). An outline too straight to tell gives both sides.
    """
    area = sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(raw, raw[1:] + raw[:1], strict=True)
    ) / 2
    perimeter = sum(math.dist(a, b) for a, b in zip(raw, raw[1:], strict=False))
    # Inside on the left of the way it goes, or on the right; both when unsure.
    if abs(area) < 0.02 * perimeter * perimeter:
        sides: tuple[int, ...] = (1, -1)
    else:
        sides = (1,) if area > 0 else (-1,)
    pixels: set[int] = set()
    for (ax, ay), (bx, by) in zip(raw, raw[1:], strict=False):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if not length:
            continue
        steps = max(1, round(length / _PX_MM))
        for side in sides:
            nx, ny = -dy / length * side, dx / length * side
            for k in range(steps):
                t = (k + 0.5) / steps
                x = ax + dx * t + nx * _PX_MM / 2
                y = ay + dy * t + ny * _PX_MM / 2
                px, py = _to_px(x, y)
                gx, gy = math.floor(px), math.floor(py)
                if 0 <= gx < _SIZE and 0 <= gy < _SIZE:
                    pixels.add(gy * _SIZE + gx)
    return pixels


def _region(
    grid: bytearray, taken: bytearray, fences: _Fences, seeds: list[int]
) -> set[int] | None:
    """The free floor connected to the seeds; one room's floor on recent robots."""
    values = [grid[i] for i in seeds]
    room_values = [v for v in values if v >= _ROOM_VALUES]
    # Recent robots give each room its own value: stay on the room's.
    only = max(set(room_values), key=room_values.count) if len(room_values) > len(values) / 2 else None
    region: set[int] = set()
    queue = deque(i for i in seeds if only is None or grid[i] == only)
    region.update(queue)
    while queue:
        i = queue.popleft()
        gx = i % _SIZE
        steps = []
        if gx < _SIZE - 1 and not fences.right[i]:
            steps.append(i + 1)
        if gx > 0 and not fences.right[i - 1]:
            steps.append(i - 1)
        if i + _SIZE < _SIZE * _SIZE and not fences.down[i]:
            steps.append(i + _SIZE)
        if i >= _SIZE and not fences.down[i - _SIZE]:
            steps.append(i - _SIZE)
        for n in steps:
            if n in region or taken[n]:
                continue
            value = grid[n]
            if (only is None and _is_floor(value)) or (only is not None and value == only):
                region.add(n)
                if len(region) > _MAX_REGION:
                    return None
                queue.append(n)
    return region


def _outer_border(region: set[int]) -> list[tuple[int, int]]:
    """The outer border of a set of pixels, as its corners in grid units."""
    # Each pixel side with no region pixel behind it, turning around the region.
    nexts: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for i in region:
        gx, gy = i % _SIZE, i // _SIZE
        if gy == 0 or (i - _SIZE) not in region:  # top side, going right
            nexts.setdefault((gx, gy), []).append((gx + 1, gy))
        if gx == _SIZE - 1 or (i + 1) not in region:  # right side, going down
            nexts.setdefault((gx + 1, gy), []).append((gx + 1, gy + 1))
        if gy == _SIZE - 1 or (i + _SIZE) not in region:  # bottom side, going left
            nexts.setdefault((gx + 1, gy + 1), []).append((gx, gy + 1))
        if gx == 0 or (i - 1) not in region:  # left side, going up
            nexts.setdefault((gx, gy + 1), []).append((gx, gy))
    loops: list[list[tuple[int, int]]] = []
    while nexts:
        start = next(iter(nexts))
        loop = [start]
        point = start
        while True:
            targets = nexts.get(point)
            if not targets:
                break
            target = targets.pop()
            if not targets:
                del nexts[point]
            if target == start:
                break
            loop.append(target)
            point = target
        if len(loop) >= 4:
            loops.append(loop)
    if not loops:
        return []
    outer = max(loops, key=lambda loop: abs(_area(loop)))
    return _corners(outer)


def _area(loop: list[tuple[int, int]]) -> float:
    return sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1], strict=True)
    ) / 2


def _corners(loop: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Drop the points in the middle of a straight side."""
    n = len(loop)
    kept = []
    for k in range(n):
        (ax, ay), (bx, by), (cx, cy) = loop[k - 1], loop[k], loop[(k + 1) % n]
        if (bx - ax) * (cy - by) != (by - ay) * (cx - bx):
            kept.append(loop[k])
    return kept


def _distance_to_border(point: list[float], border: list[list[float]]) -> float:
    px, py = point
    best = math.inf
    for (ax, ay), (bx, by) in zip(border, border[1:] + border[:1], strict=True):
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = 0.0 if not length else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def rebuild_room(
    grid: bytearray,
    raw: list[list[float]],
    taken_rooms: list[list[list[float]]],
    fences: _Fences,
    others_cut: list[list[list[float]]] = (),  # type: ignore[assignment]
) -> list[list[float]] | None:
    """The outline of a room cut short, rebuilt from the map image; None if unsure.

    ``raw`` is the outline the robot sent (cut), ``taken_rooms`` the complete outlines
    of other rooms, ``others_cut`` the outlines of the other rooms cut short, in mm.
    """
    taken = bytearray(_SIZE * _SIZE)
    for polygon in taken_rooms:
        _fill_polygon(taken, polygon)
    seeds = sorted(i for i in _inside_pixels(raw) if _is_floor(grid[i]) and not taken[i])
    if len(seeds) < len(raw) / 4:
        return None  # the image does not have this room's floor along its outline
    region = _region(grid, taken, fences, seeds)
    if not region:
        return None
    # Ran into another room cut short (a doorway no outline crosses): unsure.
    for other in others_cut:
        inside = _inside_pixels(other)
        if inside and len(inside & region) > max(10, 0.05 * len(inside)):
            return None
    border = [_to_mm(gx, gy) for gx, gy in _outer_border(region)]
    if len(border) < 4:
        return None
    on_border = sum(_distance_to_border(p, border) <= _NEAR_MM for p in raw)
    if on_border < _MIN_ON_BORDER * len(raw):
        return None
    return border


def rebuild_rooms(
    pieces: dict[int, bytes],
    cut: dict[int, list[list[float]]],
    complete: list[list[list[float]]],
) -> dict[int, list[list[float]]]:
    """Rebuild the rooms cut short (``cut``: the outline the robot sent, by room id).

    ``complete`` are the outlines of the rooms the robot sent whole. Only the rooms the
    map image can tell are returned; each one rebuilt is taken for the next ones.
    """
    grid = build_grid(pieces)
    fences = _Fences()
    for polygon in complete:
        fences.add(polygon, closed=True)
    for raw in cut.values():
        fences.add(raw, closed=False)
    taken_rooms = list(complete)
    rebuilt: dict[int, list[list[float]]] = {}
    for room_id, raw in cut.items():
        others_cut = [r for other, r in cut.items() if other != room_id and other not in rebuilt]
        if outline := rebuild_room(grid, raw, taken_rooms, fences, others_cut):
            rebuilt[room_id] = outline
            taken_rooms.append(outline)
    return rebuilt
