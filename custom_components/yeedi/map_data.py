"""Live map data of a robot, for the yeedi map card.

Yeedi robots do not send a ready-made map image the way recent Deebots do, but they do
report everything a card needs to draw one:

- the outline of every room (``getMapSubSet``, already requested by deebot-client),
- the position of the robot and of the dock (``onPos`` / ``getPos``),
- the cleaning state, used here to start a new trace when a cleaning begins.

The trace is built from the robot positions received while it cleans, so it is lost
when Home Assistant restarts during a cleaning.

Yeedi robots only send the outline of the rooms now and then, mostly while cleaning (the
rest of the time ``getMapSubSet`` answers with an empty value). Outlines are therefore
asked again when a cleaning starts, and kept in Home Assistant's storage once received.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import hashlib
import json
import logging
import re
import time
from typing import Any
import zlib

from deebot_client.device import Device
from deebot_client.events import (
    CachedMapInfoEvent,
    MajorMapEvent,
    MapSetType,
    MinorMapEvent,
    MapSubsetEvent,
    PositionsEvent,
    RoomsEvent,
    StateEvent,
    StatsEvent,
)
from deebot_client.events.map import MapInfoEvent
from deebot_client.models import State

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.helpers.storage import Store

from .commands import CleanJobEvent, _cut_short, _room_outlines
from .const import DOMAIN
from .room_rebuild import NOT_IN_USE_CRC32S, floor_plan, piece_pixels, rebuild_rooms

_LOGGER = logging.getLogger(__name__)

_NUMBER_PAIR = re.compile(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")
_MIN_STEP_MM = 40  # ignore positions closer than this to the last trace point
_MAX_TRACE_POINTS = 4000
_POLL_INTERVAL = 3.0  # seconds, while the robot moves
# A robot that pushed its position this recently is not asked for it (most models push
# it as they move: asking on top of it doubled the traffic).
_PUSHED_RECENTLY_S = 2 * _POLL_INTERVAL
_NOTIFY_DELAY = 0.5  # seconds, to group bursts of events
_MOVING = (State.CLEANING, State.RETURNING)
_ROOMS_RETRY_DELAYS = (0, 45, 150, 400)  # seconds after a cleaning starts
_STORAGE_VERSION = 1
# Rooms cut short that a right angle cannot close are rebuilt from the map image (#5).
_PIXELS_EVERY = 900.0  # seconds between two requests of the map image
_PIXELS_TRIES = 3  # requests per start of Home Assistant, at most (robots may not answer)
_IMAGE_EVERY = 1800.0  # seconds between two requests of the map image for the card
_REBUILD_DELAY = 3.0  # seconds after the last piece of the image, before rebuilding
# Progress and estimated end of a cleaning (see ``estimate``).
_MAX_POSITION_GAP = 20.0  # seconds: a longer silence is not counted as time in a room
_DEFAULT_RATE = 1.2  # min/m² before anything is learned (a first-pass robot)
_MIN_ROOM_MINUTES = 2.0
_LEARN_MIN_MINUTES = 1.0  # a shorter stay is a room merely crossed
_LEARN_MIN_RATE = 0.3  # min/m²: below this the room was crossed, not cleaned
_DONE_FRACTION = 0.5  # a planned room with this share of its estimate is done
_MAX_CLEANING_HOURS = 4
_HISTORY_SIZE = 20  # cleanings kept in the history


def _parse_outline(coordinates: str | None) -> list[list[float]]:
    """Return the points of an outline given as 'x,y;x,y;...'."""
    if not coordinates:
        return []
    return [[float(x), float(y)] for x, y in _NUMBER_PAIR.findall(coordinates)]


def _room_outline(coordinates: str | None) -> list[list[float]]:
    return _close_outline(_parse_outline(coordinates))


def _raw_key(points: list[list[float]]) -> str:
    """Short fingerprint of an outline as the robot sent it."""
    return hashlib.sha1(json.dumps(points).encode(), usedforsecurity=False).hexdigest()[:16]


def _close_outline(points: list[list[float]]) -> list[list[float]]:
    """Close an outline the robot cut short with a right angle, not a diagonal.

    Yeedi robots cut the outline of a large room (see ``commands._outline_is_closed``),
    and the map then joins its last point to its first one straight across the room.
    Rooms are drawn with right angles, so one corner is added instead: the one that
    turns square from the last wall, or else the other one, as long as the new walls
    cross none of the room's. When neither fits, the outline is left as it is.
    """
    if len(points) < 4:
        return points
    (fx, fy), (lx, ly) = points[0], points[-1]
    if not _cut_short(points) or fx == lx or fy == ly:
        return points
    px, _py = points[-2]
    corners = [[fx, ly], [lx, fy]]
    if px != lx:  # the last wall is horizontal: go on vertically first
        corners.reverse()
    edges = list(zip(points[1:-2], points[2:-1], strict=True))
    for corner in corners:
        if _backtracks(points[-1], corner, points[-2]) or _backtracks(
            points[0], corner, points[1]
        ):
            continue
        new = ((points[-1], corner), (corner, points[0]))
        if not any(_segments_meet(a, b, c, d) for a, b in new for c, d in edges):
            return [*points, corner]
    return points


def _backtracks(start: list[float], to: list[float], neighbour: list[float]) -> bool:
    """Would going from ``start`` to ``to`` run back over the wall to ``neighbour``?"""
    ax, ay = to[0] - start[0], to[1] - start[1]
    bx, by = neighbour[0] - start[0], neighbour[1] - start[1]
    return ax * by == ay * bx and ax * bx + ay * by > 0


def _segments_meet(
    a: list[float], b: list[float], c: list[float], d: list[float]
) -> bool:
    """Do segments ab and cd touch or cross (overlapping included)?"""

    def side(p: list[float], q: list[float], r: list[float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def within(p: list[float], q: list[float], r: list[float]) -> bool:
        return min(p[0], q[0]) <= r[0] <= max(p[0], q[0]) and min(
            p[1], q[1]
        ) <= r[1] <= max(p[1], q[1])

    d1, d2 = side(c, d, a), side(c, d, b)
    d3, d4 = side(a, b, c), side(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and d1 and d2 and ((d3 > 0) != (d4 > 0)) and d3 and d4:
        return True
    return (
        (d1 == 0 and within(c, d, a))
        or (d2 == 0 and within(c, d, b))
        or (d3 == 0 and within(a, b, c))
        or (d4 == 0 and within(a, b, d))
    )


def _point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
    """Ray casting: is (x, y) inside the polygon?"""
    inside = False
    n = len(polygon)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def _polygon_area_m2(polygon: list[list[float]]) -> float:
    """Area of an outline given in millimetres, in square metres (shoelace)."""
    n = len(polygon)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2 / 1_000_000


def _position_kind(position: Any) -> str:
    """Return 'robot', 'dock' or '' for a deebot-client position."""
    name = str(getattr(position.type, "name", position.type)).upper()
    if "CHARGER" in name:
        return "dock"
    if "DEEBOT" in name:
        return "robot"
    return ""


def area_names(
    hass: HomeAssistant, entity_id: str, map_id: str | None = None
) -> dict[str, str]:
    """Return {room id: HA area name} from the vacuum's segment-to-area mapping.

    Home Assistant lets the user associate the robot's segments with the areas of the
    home (entity settings of the vacuum). Those area names are the names of the rooms
    everywhere (card, sensors, history, ``yeedi.clean_rooms``), so the rooms are named
    once, in one place: the robot only knows generic names, and the names given in the
    yeedi app do not come through the cloud.

    With ``map_id``, only the rooms of that map: the segments of the robot's other maps
    stay mapped too, and their room numbers start at 1 as well.
    """
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        return {}
    mapping = (entry.options.get("vacuum") or {}).get("area_mapping") or {}
    areas = ar.async_get(hass)
    out: dict[str, str] = {}
    for area_id, segment_ids in mapping.items():
        area = areas.async_get_area(area_id)
        if area is None:
            continue
        for segment_id in segment_ids:
            # segment id = "<map id>_<room id>"
            segment_map, _, room_id = str(segment_id).rpartition("_")
            if map_id is None or segment_map == map_id:
                out[room_id] = area.name
    return out


class YeediMapData:
    """Collects the map data of one robot and tells listeners when it changes."""

    def __init__(self, hass: HomeAssistant, device: Device) -> None:
        """Initialize."""
        self._hass = hass
        self._device = device
        self._map_id: str | None = None
        self._rooms: dict[int, dict[str, Any]] = {}
        # Virtual walls and no-mop zones set in the yeedi app: {id: points}.
        self._walls: dict[int, list[list[float]]] = {}
        self._no_mop: dict[int, list[list[float]]] = {}
        self._robot: dict[str, float] | None = None
        self._dock: dict[str, float] | None = None
        self._trace: list[list[float]] = []
        self._trace_start: float | None = None
        # Changes when the trace starts again or is thinned out, not when it grows: the
        # card then gets it whole, else only its new points (see websocket_api).
        self._trace_version = 0
        self._state: State | None = None
        # Progress of the current cleaning: the rooms asked for (None = the whole
        # home, [] = a zone: no room estimate), the room the robot is in, the time
        # spent in each room and the order they were entered.
        self._plan: list[int] | None = None
        # Map image pieces (pixels, crc32) to rebuild the rooms the robot cut short.
        self._pieces: dict[int, bytes] = {}
        self._piece_crc: dict[int, int] = {}
        self._pixels_asked: float | None = None
        self._pixels_tries = 0
        self._pixels_unsubscribers: list[Callable[[], None]] = []
        self._image: dict[int, int] = {}  # crc32 of each piece of the last image, in use
        self._image_map_id: str | None = None
        self._fetching: dict[int, asyncio.Task] = {}  # pieces asked for, not answered yet
        self._asked: dict[int, int] = {}  # piece -> crc32 it was asked for (once each)
        self._rebuild_tried: tuple[frozenset, frozenset] | None = None
        self._rebuild_handle: asyncio.TimerHandle | None = None
        self._rebuild_task: asyncio.Task | None = None
        # Floor and walls of the map image, drawn by the card behind the rooms. Only
        # fetched once a card has asked for the map (``want_image``).
        self._plan_image: dict[str, Any] | None = None
        self._image_wanted = False
        self._image_asked: float | None = None
        self._plan_built: frozenset | None = None
        self._plan_handle: asyncio.TimerHandle | None = None
        self._plan_task: asyncio.Task | None = None
        # The job the robot reports (rooms, zones), shown by the card; None without one.
        self._job: CleanJobEvent | None = None
        # Since when the robot's job is paused (kept across restarts); None otherwise.
        self._job_paused_at: float | None = None
        self._room_id: int | None = None
        self._room_time: dict[int, float] = {}
        self._room_order: list[int] = []
        self._last_position_at: float | None = None
        self._learned = False
        # What a cleaning taught: minutes per room and the order of a full cleaning.
        self._durations: dict[int, float] = {}
        self._full_order: list[int] = []
        # Past cleanings, oldest first: {start, end, minutes, area, rooms, result}.
        self._history: list[dict[str, Any]] = []
        self._area: float | None = None  # m2 cleaned so far (robot statistics)
        self._recorded: float | None = None  # start of the last cleaning written
        self._listeners: list[Callable[[], None]] = []
        self._cleaning_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._unsubscribers: list[Callable[[], None]] = []
        self._notify_handle: asyncio.TimerHandle | None = None
        self._poll_task: asyncio.Task | None = None
        self._rooms_task: asyncio.Task | None = None
        self._updated = time.time()
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORAGE_VERSION, f"yeedi.map_{device.device_info['did']}"
        )
        self._save_handle: asyncio.TimerHandle | None = None

    # ------------------------------------------------------------------ names

    def _vacuum_entity_id(self) -> str | None:
        """Entity id of the robot's vacuum entity (it holds the room-to-area mapping)."""
        return er.async_get(self._hass).async_get_entity_id(
            "vacuum", DOMAIN, f"{self._device.device_info['did']}_vacuum"
        )

    def room_names(self) -> dict[int, str]:
        """Name of each room: its Home Assistant area when it has one, else the robot's."""
        names = {i: r.get("name") or "" for i, r in self._rooms.items()}
        entity_id = self._vacuum_entity_id()
        if entity_id is not None:
            map_id = str(self._map_id) if self._map_id else None
            for room_id, name in area_names(self._hass, entity_id, map_id).items():
                if room_id.lstrip("-").isdigit() and int(room_id) in names:
                    names[int(room_id)] = name
        return names

    @callback
    def _on_registry_update(self, event: Event) -> None:
        """The rooms were associated with other areas: sensors show the new names."""
        if event.data.get("entity_id") == self._vacuum_entity_id():
            self._schedule_notify()

    # ------------------------------------------------------------------ setup

    async def async_start(self) -> None:
        """Load the saved outlines and subscribe to the robot's events."""
        try:
            saved = await self._store.async_load()
        except Exception:  # a damaged file must not stop the integration
            _LOGGER.warning("Saved map of %s unreadable, starting empty", self._store.key)
            saved = None
        if saved:
            self._map_id = saved.get("map_id")
            self._dock = saved.get("dock")
            for key, target in (("walls", self._walls), ("no_mop", self._no_mop)):
                for item in saved.get(key) or []:
                    try:
                        target[int(item["id"])] = list(item.get("points") or [])
                    except (KeyError, TypeError, ValueError):
                        continue
            for room in saved.get("rooms", []):
                try:
                    room_id = int(room["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                self._rooms[room_id] = {
                    "id": room_id,
                    "name": room.get("name", ""),
                    "outline": _close_outline(room.get("outline") or []),
                    # Rebuilt from the map image: from which cut outline of the robot.
                    "rebuilt_from": room.get("rebuilt_from"),
                }
            for key, value in (saved.get("durations") or {}).items():
                try:
                    self._durations[int(key)] = float(value)
                except (TypeError, ValueError):
                    continue
            self._full_order = [
                int(i) for i in saved.get("full_order") or [] if str(i).lstrip("-").isdigit()
            ]
            self._history = [h for h in saved.get("history") or [] if isinstance(h, dict)][-_HISTORY_SIZE:]
            paused_at = saved.get("job_paused_at")
            self._job_paused_at = float(paused_at) if isinstance(paused_at, (int, float)) else None
            image = saved.get("image")
            if isinstance(image, dict) and isinstance(image.get("rle"), str):
                self._plan_image = image
        events = self._device.events
        self._unsubscribers += [
            events.subscribe(StateEvent, self._on_state),
            events.subscribe(PositionsEvent, self._on_positions),
            events.subscribe(RoomsEvent, self._on_rooms),
            events.subscribe(MapSubsetEvent, self._on_map_subset),
            events.subscribe(CachedMapInfoEvent, self._on_map_info),
            events.subscribe(MapInfoEvent, self._on_outlines),
            events.subscribe(StatsEvent, self._on_stats),
            events.subscribe(CleanJobEvent, self._on_job),
            self._hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update
            ),
        ]

    def stop(self) -> None:
        """Unsubscribe from everything (a pending save is written with a short delay)."""
        for unsubscribe in self._unsubscribers + self._pixels_unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._pixels_unsubscribers.clear()
        if self._notify_handle is not None:
            self._notify_handle.cancel()
        if self._poll_task is not None:
            self._poll_task.cancel()
        if self._rooms_task is not None:
            self._rooms_task.cancel()
        if self._rebuild_handle is not None:
            self._rebuild_handle.cancel()
        if self._rebuild_task is not None:
            self._rebuild_task.cancel()
        if self._plan_handle is not None:
            self._plan_handle.cancel()
        if self._plan_task is not None:
            self._plan_task.cancel()
        for task in list(self._fetching.values()):
            task.cancel()
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_now()

    async def async_stop(self) -> None:
        """Unsubscribe from everything and write a pending save right away."""
        pending = self._save_handle is not None
        if pending:
            self._save_handle.cancel()
            self._save_handle = None
        self.stop()
        if pending:
            await self._store.async_save(self._to_save())

    # ---------------------------------------------------------------- events

    async def _on_map_info(self, event: CachedMapInfoEvent) -> None:
        current = next((m for m in event.maps if m.using), None)
        if current is not None and current.id != self._map_id:
            self._map_id = current.id
            self._schedule_notify()

    async def _on_rooms(self, event: RoomsEvent) -> None:
        if getattr(event, "map_id", None):
            self._map_id = str(event.map_id)
        seen = set()
        for room in event.rooms:
            seen.add(room.id)
            entry = self._rooms.setdefault(room.id, {"id": room.id, "outline": []})
            entry["name"] = room.name
            if self._set_outline(entry, getattr(room, "coordinates", "")):
                self._schedule_save()
        for room_id in set(self._rooms) - seen:
            self._rooms.pop(room_id)
            self._schedule_save()
        self._schedule_notify()

    async def _on_outlines(self, event: MapInfoEvent) -> None:
        """Room outlines of the robots built on recent Ecovacs (M16 Infinity).

        Like the yeedi vac station, they send the outlines in ``onMapInfo_V2``, but
        marked as an Ecovacs message (``outlineVer``): deebot-client turns it into a
        ``MapInfoEvent`` for its own map, in the same format as the yeedi one.
        """
        if self._map_id and str(event.map_id) != str(self._map_id):
            return
        try:
            outlines = _room_outlines(event.info)
        except Exception:  # noqa: BLE001 - a damaged message must not break the map
            _LOGGER.debug("Could not read the room outlines of map %s", event.map_id)
            return
        for room_id, coordinates in outlines.items():
            await self._on_map_subset(MapSubsetEvent(room_id, MapSetType.ROOMS, coordinates))

    async def _on_map_subset(self, event: MapSubsetEvent) -> None:
        if event.type in (MapSetType.VIRTUAL_WALLS, MapSetType.NO_MOP_ZONES):
            target = self._walls if event.type is MapSetType.VIRTUAL_WALLS else self._no_mop
            points = _parse_outline(event.coordinates)
            if points and target.get(event.id) != points:
                target[event.id] = points
                self._schedule_save()
                self._schedule_notify()
            return
        if event.type is not MapSetType.ROOMS:
            return
        entry = self._rooms.setdefault(event.id, {"id": event.id, "outline": []})
        if event.name:
            entry.setdefault("name", event.name)
        if self._set_outline(entry, event.coordinates):
            self._schedule_save()
        self._schedule_notify()

    def _set_outline(self, entry: dict[str, Any], coordinates: str | None) -> bool:
        """Take an outline the robot sent; True if the room's outline changed.

        A room cut short (#5) is closed with a right angle when it can be, until the
        map image rebuilds it (``_rebuild``): a right angle is a guess, wrong for an
        L-shaped room. An outline rebuilt from the same cut one is kept: the robot sends
        the same cut outline at every cleaning.
        """
        raw = _parse_outline(coordinates)
        if not raw:
            return False
        outline = _close_outline(raw)
        cut = _cut_short(raw)
        key = _raw_key(raw)
        entry["raw"], entry["cut"] = raw, cut
        if cut and entry.get("rebuilt_from") == key and entry.get("outline"):
            return False
        if entry.get("rebuilt_from") not in (None, key):
            entry["rebuilt_from"] = None  # the robot's map changed: rebuild again
        if cut:
            self._ask_pixels()
        if outline != entry.get("outline"):
            entry["outline"] = outline
            return True
        return False

    # ------------------------------------------------------- rooms cut short (#5)

    def _cut_rooms(self) -> dict[int, list[list[float]]]:
        """Rooms still cut short (not rebuilt), with the outline the robot sent."""
        return {
            room_id: room["raw"]
            for room_id, room in self._rooms.items()
            if room.get("cut") and room.get("raw") and not room.get("rebuilt_from")
        }

    def _ask_pixels(self) -> None:
        """Get the map image, to rebuild the rooms cut short.

        Nothing is asked of a robot whose rooms are all whole: the map image events are
        only followed from the first room cut short (following them asks for it). The
        robot is asked now and then, a few times at most (it may not answer).
        deebot-client drops an image equal to the last one: the last one is used again
        for what it still lacks (pieces, a room whose outline changed).
        """
        map_caps = self._device.capabilities.map
        if map_caps is None or map_caps.major is None or map_caps.minor is None:
            return
        if self._image:
            self._schedule_rebuild()  # with the image already known (see _rebuild)
        now = time.monotonic()
        if self._pixels_asked is not None and now - self._pixels_asked < _PIXELS_EVERY:
            return
        if self._pixels_tries >= _PIXELS_TRIES:
            return
        self._pixels_asked = now
        self._pixels_tries += 1
        self._asked.clear()  # pieces the robot did not send are asked for again
        _LOGGER.debug("Room outline cut short: asking for the map image")
        self._follow_pixels()
        self._device.events.request_refresh(MajorMapEvent)

    def _follow_pixels(self) -> None:
        """Follow the map image events (following them asks the robot for the image)."""
        events = self._device.events
        if not self._pixels_unsubscribers:
            self._pixels_unsubscribers = [
                events.subscribe(MajorMapEvent, self._on_major_map),
                events.subscribe(MinorMapEvent, self._on_minor_map),
            ]

    # ------------------------------------------- floor and walls behind the rooms

    @property
    def image(self) -> dict[str, Any] | None:
        """Floor and walls of the map image for the card (see ``floor_plan``)."""
        plan = self._plan_image
        if plan is None:
            return None
        # Not the picture of another floor (robots that keep one map per floor).
        if plan.get("map_id") and self._map_id and plan["map_id"] != self._map_id:
            return None
        return plan

    def want_image(self) -> None:
        """A card shows the map: get the image of the floor and walls, now and then.

        Nothing is asked of the robot as long as no card shows its map. The image is
        asked for when a card opens (at most every 30 minutes) and when a cleaning
        ends; only the pieces that changed are fetched.
        """
        self._image_wanted = True
        self._ask_image()

    def _ask_image(self) -> None:
        map_caps = self._device.capabilities.map
        if map_caps is None or map_caps.major is None or map_caps.minor is None:
            return
        now = time.monotonic()
        if self._image_asked is not None and now - self._image_asked < _IMAGE_EVERY:
            return
        self._image_asked = now
        self._asked.clear()  # pieces the robot did not send are asked for again
        self._follow_pixels()
        self._device.events.request_refresh(MajorMapEvent)
        if self._image:
            self._schedule_plan()  # the image did not change: the one already known

    def _schedule_plan(self) -> None:
        if self._plan_handle is not None:
            self._plan_handle.cancel()
        self._plan_handle = self._hass.loop.call_later(_REBUILD_DELAY, self._start_plan)

    @callback
    def _start_plan(self) -> None:
        self._plan_handle = None
        if self._plan_task is not None and not self._plan_task.done():
            self._schedule_plan()
            return
        self._plan_task = self._hass.async_create_background_task(
            self._build_plan(), name="yeedi_map_plan"
        )

    async def _build_plan(self) -> None:
        """Turn the map image into the floor and walls the card draws."""
        if not self._image or any(index not in self._pieces for index in self._image):
            return  # never from a part of the image
        built = frozenset(self._piece_crc.items())
        if built == self._plan_built:
            return
        try:
            plan = await self._hass.async_add_executor_job(floor_plan, dict(self._pieces))
        except Exception:  # noqa: BLE001 - never break the map for this
            _LOGGER.debug("Could not read the floor of the map image", exc_info=True)
            return
        self._plan_built = built
        if plan is not None:
            plan["map_id"] = self._image_map_id
        if (plan or {}).get("key") != (self._plan_image or {}).get("key"):
            self._plan_image = plan
            self._schedule_save()
            self._schedule_notify()

    async def _on_major_map(self, event: MajorMapEvent) -> None:
        """The pieces the map image is made of now: fetch the missing ones, if needed."""
        if not event.requested:
            return
        self._image = {
            index: crc for index, crc in enumerate(event.values) if crc not in NOT_IN_USE_CRC32S
        }
        self._image_map_id = event.map_id
        for index in set(self._pieces) - set(self._image):
            self._pieces.pop(index, None)
            self._piece_crc.pop(index, None)
        if not self._cut_rooms() and not self._image_wanted:
            return
        if not self._fetch_missing():
            if self._cut_rooms():
                self._schedule_rebuild()
            if self._image_wanted:
                self._schedule_plan()

    def _fetch_missing(self) -> bool:
        """Ask for the pieces of the image that changed, each once; True if some are not in.

        A piece received meanwhile may already be newer than the image (the robot maps
        on while it cleans): it is not asked for again, it is the one to use.
        """
        missing = [index for index in self._image if index not in self._pieces]
        map_caps = self._device.capabilities.map
        if map_caps is None or map_caps.minor is None or self._image_map_id is None:
            return bool(missing)
        for index, crc in self._image.items():
            if self._piece_crc.get(index) == crc or self._asked.get(index) == crc:
                continue
            if index in self._fetching:
                continue
            self._asked[index] = crc
            task = self._hass.async_create_background_task(
                self._fetch_piece(map_caps.minor, index, self._image_map_id),
                name=f"yeedi_map_piece_{index}",
            )
            if not task.done():  # (a task may run to its end at once)
                self._fetching[index] = task
        return bool(missing)

    async def _fetch_piece(self, minor: Any, index: int, map_id: str) -> None:
        try:
            await self._device.execute_command(minor.execute(index, map_id))
        finally:
            self._fetching.pop(index, None)

    async def _on_minor_map(self, event: MinorMapEvent) -> None:
        pixels = piece_pixels(event.value)
        if pixels is None:
            return
        self._pieces[event.index] = pixels
        self._piece_crc[event.index] = zlib.crc32(pixels)
        if self._cut_rooms():
            self._schedule_rebuild()
        if self._image_wanted:
            self._schedule_plan()

    def _schedule_rebuild(self) -> None:
        if self._rebuild_handle is not None:
            self._rebuild_handle.cancel()
        self._rebuild_handle = self._hass.loop.call_later(
            _REBUILD_DELAY, self._start_rebuild
        )

    @callback
    def _start_rebuild(self) -> None:
        self._rebuild_handle = None
        if self._rebuild_task is not None and not self._rebuild_task.done():
            self._schedule_rebuild()  # once the running one is done
            return
        self._rebuild_task = self._hass.async_create_background_task(
            self._rebuild(), name="yeedi_map_rebuild"
        )

    async def _rebuild(self) -> None:
        """Rebuild the rooms cut short from the map image, where it can tell."""
        cut = self._cut_rooms()
        if not cut or not self._image:
            return
        if self._fetch_missing():
            return  # never from a part of the image: rebuilt once the pieces are in
        # The same rooms from the same image give the same answer: once is enough.
        tried = (
            frozenset((room_id, _raw_key(raw)) for room_id, raw in cut.items()),
            frozenset(self._piece_crc.items()),
        )
        if tried == self._rebuild_tried:
            return
        self._rebuild_tried = tried
        # Rooms sent whole, and the ones already rebuilt (not a right-angle guess).
        complete = [
            room["outline"]
            for room_id, room in self._rooms.items()
            if room_id not in cut and len(room["outline"]) > 2
        ]
        try:
            rebuilt = await self._hass.async_add_executor_job(
                rebuild_rooms, dict(self._pieces), cut, complete
            )
        except Exception:  # noqa: BLE001 - never break the map for this
            _LOGGER.debug("Could not rebuild the rooms cut short", exc_info=True)
            return
        for room_id, outline in rebuilt.items():
            room = self._rooms.get(room_id)
            if room is None or room.get("raw") != cut[room_id]:
                continue  # the robot sent another outline meanwhile
            _LOGGER.debug(
                "Room %s rebuilt from the map image (%s corners)", room_id, len(outline)
            )
            room["outline"] = outline
            room["rebuilt_from"] = _raw_key(cut[room_id])
        for room_id in set(cut) - set(rebuilt):
            _LOGGER.debug("Room %s: the map image cannot tell its missing walls", room_id)
        if rebuilt:
            self._schedule_save()
            self._schedule_notify()

    async def _on_state(self, event: StateEvent) -> None:
        previous, self._state = self._state, event.state
        if event.state is State.CLEANING and previous not in (
            State.CLEANING,
            State.PAUSED,
            State.RETURNING,
        ):
            # A new cleaning: start a new trace and a new progress record.
            self._trace = []
            self._trace_version += 1
            self._trace_start = time.time()
            self._room_id = None
            self._room_time = {}
            self._room_order = []
            self._last_position_at = None
            self._learned = False
            self._area = None
            if any(not r["outline"] for r in self._rooms.values()) or not self._rooms:
                self._start_rooms_refresh()
        if event.state in _MOVING:
            self._start_polling()
        else:
            self._last_position_at = None
        if event.state is State.DOCKED and previous in _MOVING + (State.PAUSED,):
            self._learn()
        if event.state in (State.DOCKED, State.IDLE) and previous in _MOVING + (State.PAUSED,):
            self._record(event.state)
            if self._image_wanted:
                self._image_asked = None  # the robot may have mapped more: ask again
                self._ask_image()
        self._schedule_notify()

    async def _on_job(self, event: CleanJobEvent) -> None:
        """The job the robot reports: what it really cleans, wherever it was started.

        It also corrects the plan of the progress estimate (a job started from the app
        or carried on after a pause is not the one Home Assistant last sent).
        """
        job = event if event.active else None
        if job is not None:
            if job.rooms:
                self._plan = list(job.rooms)
            elif job.zones:
                self._plan = []
            elif job.kind == "auto":
                self._plan = None
        paused = job is not None and job.motion == "pause"
        if paused and self._job_paused_at is None:
            self._job_paused_at = time.time()
            self._schedule_save()
        elif not paused and self._job_paused_at is not None:
            self._job_paused_at = None
            self._schedule_save()
        if job != self._job:
            self._job = job
            self._schedule_notify()

    @property
    def job_paused_since(self) -> float | None:
        """When the job the robot reports was paused (timestamp); None if it is not."""
        if self._job is None or self._job.motion != "pause":
            return None
        return self._job_paused_at

    async def _on_stats(self, event: StatsEvent) -> None:
        if self._state in _MOVING + (State.PAUSED,) and event.area:
            self._area = float(event.area)

    def _record(self, end_state: State) -> None:
        """Write the cleaning that just ended in the history (once per cleaning)."""
        start = self._trace_start
        if start is None or start == self._recorded:
            return
        end = time.time()
        minutes = (end - start) / 60
        if minutes < 1:
            return
        self._recorded = start
        names = self.room_names()
        self._history.append(
            {
                "start": round(start),
                "end": round(end),
                "minutes": round(minutes),
                "area": self._area,
                "rooms": [names.get(i) or str(i) for i in self._room_order],
                # Back on the dock: finished; stopped elsewhere: interrupted.
                "result": "finished" if end_state is State.DOCKED else "stopped",
            }
        )
        del self._history[:-_HISTORY_SIZE]
        self._schedule_save()
        for listener in list(self._cleaning_listeners):
            listener(dict(self._history[-1]))

    @property
    def trace_version(self) -> int:
        """Changes when the trace starts again or is thinned out (not as it grows)."""
        return self._trace_version

    @property
    def image_pieces_expected(self) -> int:
        """Pieces the robot says its map image is made of (0 before it said so)."""
        return len(self._image)

    @property
    def image_pieces(self) -> int:
        """Pieces of the map image received (to rebuild the rooms cut short)."""
        return len(self._pieces)

    @property
    def history(self) -> list[dict[str, Any]]:
        """Past cleanings, most recent first."""
        return list(reversed(self._history))

    async def _on_positions(self, event: PositionsEvent) -> None:
        for position in event.positions:
            kind = _position_kind(position)
            point = {"x": position.x, "y": position.y, "a": position.a}
            if kind == "dock":
                if point != self._dock:
                    self._dock = point
                    self._schedule_save()
            elif kind == "robot":
                self._robot = point
                if self._state in (State.CLEANING, State.RETURNING):
                    self._add_to_trace(position.x, position.y)
                if self._state is State.CLEANING:
                    self._track_room(position.x, position.y)
        self._schedule_notify()

    # -------------------------------------------------------------- progress

    def set_plan(self, rooms: list[int] | None) -> None:
        """Remember what the next cleaning covers: room ids, None (all) or [] (a zone)."""
        self._plan = None if rooms is None else [int(r) for r in rooms]

    def _room_at(self, x: float, y: float) -> int | None:
        """The room containing the point, the current one first (no flicker on an edge)."""
        if self._room_id is not None:
            current = self._rooms.get(self._room_id)
            if current and _point_in_polygon(x, y, current["outline"]):
                return self._room_id
        for room in self._rooms.values():
            if _point_in_polygon(x, y, room["outline"]):
                return room["id"]
        return None

    def _track_room(self, x: float, y: float) -> None:
        now = time.time()
        room_id = self._room_at(x, y)
        if room_id is not None and self._last_position_at is not None:
            elapsed = min(now - self._last_position_at, _MAX_POSITION_GAP)
            if elapsed > 0:
                self._room_time[room_id] = self._room_time.get(room_id, 0.0) + elapsed
        self._last_position_at = now
        if room_id is not None:
            if room_id != self._room_id:
                self._room_id = room_id
            if room_id not in self._room_order:
                self._room_order.append(room_id)

    def _learn(self) -> None:
        """Back on the dock: remember how long each room took (once per cleaning)."""
        if self._learned or not self._room_time:
            return
        self._learned = True
        changed = False
        for room_id, seconds in self._room_time.items():
            minutes = seconds / 60
            area = self._room_area(room_id)
            if minutes < _LEARN_MIN_MINUTES or (area and minutes / area < _LEARN_MIN_RATE):
                continue  # only crossed, not cleaned
            old = self._durations.get(room_id)
            self._durations[room_id] = round((old + minutes) / 2 if old else minutes, 1)
            changed = True
        if self._plan is None and len(self._room_order) >= 2:
            if self._room_order != self._full_order:
                self._full_order = list(self._room_order)
                changed = True
        if changed:
            self._schedule_save()

    def _room_area(self, room_id: int) -> float:
        room = self._rooms.get(room_id)
        return _polygon_area_m2(room["outline"]) if room else 0.0

    def _estimate_minutes(self, room_id: int) -> float:
        """Minutes to clean a room: learned, else from its area and the learned rate."""
        if (learned := self._durations.get(room_id)) is not None:
            return max(_MIN_ROOM_MINUTES, learned)
        area = self._room_area(room_id)
        return max(_MIN_ROOM_MINUTES, area * self._rate()) if area else 8.0

    def _rate(self) -> float:
        """Minutes per m²: what the rooms cleaned so far taught, else a first-pass rate."""
        known = [(self._room_area(i), m) for i, m in self._durations.items()]
        known = [(a, m) for a, m in known if a > 0]
        return sum(m for _, m in known) / sum(a for a, _ in known) if known else _DEFAULT_RATE

    def _zone_minutes(self) -> float | None:
        """Minutes to clean the zones of the job the robot reports; None without one.

        From their area and the learned rate, for one pass (the robot does not say how
        many it was asked for).
        """
        zones = self._job.zones if self._job is not None else ()
        area = sum(
            abs(z[2] - z[0]) * abs(z[3] - z[1]) / 1e6 for z in zones if len(z) >= 4
        )
        return max(1.0, area * self._rate()) if area > 0 else None

    def estimate(self) -> dict[str, Any] | None:
        """Where the cleaning stands: room, minutes left, estimated end; None when idle."""
        if self._state is not State.CLEANING or self._trace_start is None:
            return None
        if self._plan == []:
            planned: list[int] = []  # a zone: no room to count
        elif self._plan is not None:
            planned = [i for i in self._plan if i in self._rooms]
        elif self._full_order:
            planned = [i for i in self._full_order if i in self._rooms]
            planned += [i for i in sorted(self._rooms) if i not in planned]
        else:
            planned = sorted(self._rooms)
        now = time.time()
        elapsed = (now - self._trace_start) / 60
        remaining: float | None = None
        if planned:
            remaining = 0.0
            for room_id in planned:
                est = self._estimate_minutes(room_id)
                spent = self._room_time.get(room_id, 0.0) / 60
                if room_id == self._room_id:
                    remaining += max(1.0, est - spent)
                elif spent >= est * _DONE_FRACTION:
                    continue  # done
                else:
                    remaining += est
        elif self._plan == [] and (zone := self._zone_minutes()) is not None:
            remaining = max(1.0, zone - elapsed)
        result: dict[str, Any] = {
            "room_id": self._room_id,
            "room": self.room_names().get(self._room_id) or None,
            "started": self._trace_start,
            "elapsed_minutes": round(elapsed, 1),
            "remaining_minutes": None if remaining is None else round(remaining),
            "end": None if remaining is None else now + remaining * 60,
            "progress": None,
            "planned": planned,
        }
        if remaining is not None and elapsed + remaining > 0:
            result["progress"] = min(99, round(elapsed / (elapsed + remaining) * 100))
        return result

    def _add_to_trace(self, x: float, y: float) -> None:
        if self._trace:
            last_x, last_y = self._trace[-1]
            if abs(last_x - x) < _MIN_STEP_MM and abs(last_y - y) < _MIN_STEP_MM:
                return
        self._trace.append([x, y])
        if len(self._trace) > _MAX_TRACE_POINTS:
            # Keep the whole shape: drop every other point of the oldest half.
            half = len(self._trace) // 2
            self._trace = self._trace[:half:2] + self._trace[half:]
            self._trace_version += 1

    # --------------------------------------------------------------- polling

    def _start_polling(self) -> None:
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = self._hass.async_create_background_task(
                self._poll_positions(), name="yeedi_map_positions"
            )

    async def _poll_positions(self) -> None:
        """Ask for the position while the robot moves, if it does not push it."""
        while self._state in _MOVING:
            if not self._position_pushed_recently():
                self._device.events.request_refresh(PositionsEvent)
            await asyncio.sleep(_POLL_INTERVAL)
        # One last time, to get the robot back on its dock.
        self._device.events.request_refresh(PositionsEvent)

    def _position_pushed_recently(self) -> bool:
        pushed_at = getattr(self._device, "position_pushed_at", None)
        return pushed_at is not None and time.monotonic() - pushed_at < _PUSHED_RECENTLY_S

    def _start_rooms_refresh(self) -> None:
        if self._rooms_task is None or self._rooms_task.done():
            self._rooms_task = self._hass.async_create_background_task(
                self._refresh_rooms(), name="yeedi_map_rooms"
            )

    async def _refresh_rooms(self) -> None:
        """Ask for the room outlines a few times while the robot cleans."""
        for i, delay in enumerate(_ROOMS_RETRY_DELAYS):
            if i:
                await asyncio.sleep(delay - _ROOMS_RETRY_DELAYS[i - 1])
            if self._rooms and all(r["outline"] for r in self._rooms.values()):
                return
            if self._state not in (State.CLEANING, State.PAUSED):
                return
            self._device.events.request_refresh(RoomsEvent)

    # --------------------------------------------------------------- storage

    def _schedule_save(self) -> None:
        if self._save_handle is None:
            self._save_handle = self._hass.loop.call_later(5, self._save_now)

    def _to_save(self) -> dict[str, Any]:
        return {
            "map_id": self._map_id,
            "dock": self._dock,
            "rooms": [
                {
                    "id": r["id"],
                    "name": r.get("name", ""),
                    "outline": r["outline"],
                    "rebuilt_from": r.get("rebuilt_from"),
                }
                for r in self._rooms.values()
            ],
            "walls": [{"id": i, "points": p} for i, p in self._walls.items()],
            "no_mop": [{"id": i, "points": p} for i, p in self._no_mop.items()],
            "durations": {str(i): m for i, m in self._durations.items()},
            "image": self._plan_image,
            "job_paused_at": self._job_paused_at,
            "full_order": list(self._full_order),
            "history": self._history,
        }

    @callback
    def _save_now(self) -> None:
        self._save_handle = None
        self._store.async_delay_save(self._to_save, 1)

    # ------------------------------------------------------------- listeners

    @callback
    def async_add_cleaning_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Call ``listener`` with each cleaning that ends (as in the history)."""
        self._cleaning_listeners.append(listener)

        def remove() -> None:
            if listener in self._cleaning_listeners:
                self._cleaning_listeners.remove(listener)

        return remove

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` when the data changes; return the remover."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _schedule_notify(self) -> None:
        self._updated = time.time()
        if self._notify_handle is None:
            self._notify_handle = self._hass.loop.call_later(
                _NOTIFY_DELAY, self._notify
            )

    @callback
    def _notify(self) -> None:
        self._notify_handle = None
        for listener in list(self._listeners):
            listener()

    # ------------------------------------------------------------------ data

    def as_dict(self) -> dict[str, Any]:
        """Return the map data, as sent to the card."""
        return {
            "map_id": self._map_id,
            "rooms": [
                {
                    "id": r["id"],
                    "name": r.get("name") or "",
                    "outline": r["outline"],
                    # Cut short by the robot (#5), and rebuilt from the map image.
                    "cut": bool(r.get("cut")),
                    "rebuilt": bool(r.get("rebuilt_from")),
                }
                for r in sorted(self._rooms.values(), key=lambda r: r["id"])
            ],
            "walls": [{"id": i, "points": p} for i, p in sorted(self._walls.items())],
            "no_mop": [{"id": i, "points": p} for i, p in sorted(self._no_mop.items())],
            "robot": self._robot,
            "dock": self._dock,
            "trace": self._trace,
            "trace_start": self._trace_start,
            "state": self._state.name.lower() if self._state is not None else None,
            "progress": self.estimate(),
            "job": None
            if self._job is None
            else {
                "kind": self._job.kind,
                "rooms": list(self._job.rooms),
                "zones": [list(z) for z in self._job.zones],
                "paused": self._job.motion == "pause",
                "paused_since": self.job_paused_since,
            },
            "history": self.history[:5],
            # The picture itself goes to the card apart, only when it changed.
            "image_key": (self.image or {}).get("key"),
            "updated": self._updated,
        }
