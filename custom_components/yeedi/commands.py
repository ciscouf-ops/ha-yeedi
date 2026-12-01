"""Commands specific to Yeedi robots.

Yeedi robots (at least the vac max, class 04z443) never answer ``getCachedMapInfo``, the
command deebot-client uses to discover the current map. They do answer
``getMapInfo_V2`` with the current map id, and the usual ``getMapSet`` / ``getMapSubSet``
pair for the rooms. ``GetMapInfoV2`` plugs that into deebot-client's map handling by
emitting the same ``CachedMapInfoEvent`` and requesting the rooms right after.

Some models (seen on the vac station, class mnx7f4) answer ``getMapSubSet`` with an empty
outline, always. They send the outlines in an ``onMapInfo_V2`` message instead, pushed
after every ``getMapInfo_V2``. ``OnYeediMapInfoV2`` reads them.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from deebot_client.commands import StationAction as _StationAction
from deebot_client.commands.json import station_action
from deebot_client.commands.json.clean import Clean, CleanArea, CleanAreaV2, CleanV2
from deebot_client.commands.json.common import (
    ExecuteCommand,
    JsonCommandWithMessageHandling,
)
from deebot_client.commands.json.life_span import GetLifeSpan
from deebot_client.commands.json.map import GetMapSet, GetMapTrace
from deebot_client.events import LifeSpan, MapSetType
from deebot_client.events.map import CachedMapInfoEvent, Map, MapSubsetEvent
from deebot_client.message import HandlingResult, HandlingState, MessageBodyDataDict
from deebot_client.messages.json.map import OnMapInfoV2
from deebot_client.rs.map import RotationAngle
from deebot_client.rs.util import decompress_base64_data

if TYPE_CHECKING:
    from deebot_client.command import Command
    from deebot_client.commands import StationAction
    from deebot_client.event_bus import EventBus
    from deebot_client.models import CleanAction, CleanMode

_LOGGER = logging.getLogger(__name__)


class GetMapInfoV2(JsonCommandWithMessageHandling, MessageBodyDataDict):
    """Get the current map id (Yeedi replacement for getCachedMapInfo)."""

    NAME = "getMapInfo_V2"

    def __init__(self) -> None:
        super().__init__({"type": "0"})

    @classmethod
    def _handle_body(cls, event_bus: EventBus, body: dict[str, Any]) -> HandlingResult:
        # The yeedi vac 2 pro (issue #9) answers {"code": 0, "msg": "ok"} with no data:
        # no map id this time, which deebot-client logged as a bug.
        if "data" not in body and body.get("code") == 0:
            return HandlingResult.success()
        return super()._handle_body(event_bus, body)

    @classmethod
    def _handle_body_data_dict(
        cls, event_bus: EventBus, data: dict[str, Any]
    ) -> HandlingResult:
        map_id = str(data.get("mid", "") or "")
        if not map_id or map_id == "0":
            return HandlingResult.analyse()

        current = Map(
            id=map_id,
            name=data.get("name") or "standard",
            using=True,
            built=True,
            angle=RotationAngle.from_int(0),
        )
        event_bus.notify(CachedMapInfoEvent(maps={current}))
        return HandlingResult(HandlingState.SUCCESS, {"map_id": map_id})

    def _handle_response(
        self, event_bus: EventBus, response: dict[str, Any]
    ) -> HandlingResult:
        result = super()._handle_response(event_bus, response)
        if result.state == HandlingState.SUCCESS and result.args:
            result.requested_commands.append(
                GetMapSet(result.args["map_id"], MapSetType.ROOMS)
            )
        return result


def _room_outlines(info: str) -> dict[int, str]:
    """Return {room id: "x,y;x,y;..."} from the ``info`` of a yeedi ``onMapInfo_V2``.

    Once decompressed, ``info`` is a list of sections, ``[name, item, item, ...]``, each
    item being ``"<room id>;<point>;<point>;..."``. Section "2" holds the outlines
    ``getMapSubSet`` gives on other models (points ``x,y``); section "1" holds the walls of
    each room (points ``x,y,kind``) and is used for a room section "2" does not have.
    """
    sections = {
        str(section[0]): section[1:]
        for section in json.loads(decompress_base64_data(info))
        if section
    }
    outlines: dict[int, str] = {}
    complete: set[int] = set()
    for name in ("2", "1"):
        for item in sections.get(name, ()):
            room_id, _, points = str(item).partition(";")
            xy = [",".join(p.split(",")[:2]) for p in points.split(";") if p.count(",")]
            if not xy or not room_id.isdigit() or int(room_id) in complete:
                continue
            closed = _outline_is_closed(xy)
            if closed or int(room_id) not in outlines:
                outlines[int(room_id)] = ";".join(xy)
            if closed:
                complete.add(int(room_id))
            else:
                _LOGGER.debug(
                    "Room %s: outline of section %s cut short (%s points, %s characters)",
                    room_id, name, len(xy), len(points),
                )
    return outlines


def _outline_is_closed(xy: list[str]) -> bool:
    """Does an outline given as ``["x,y", ...]`` come back to its first point?"""
    try:
        points = [[float(v) for v in p.split(",")[:2]] for p in xy]
    except ValueError:
        return True  # not ours to judge
    return not _cut_short(points)


def _cut_short(points: list[list[float]]) -> bool:
    """Was this outline cut before coming back to its first point?

    Yeedi robots send one point every 5 cm along the walls, and cut the text of a room
    at about 2048 characters (issue #5): a room more than about 10 m around stops
    halfway, far from its first point. Outlines given by their corners only (other
    models) have long walls between points and are never taken as cut.
    """
    if len(points) < 3:
        return False
    longest = max(
        max(abs(a[0] - b[0]), abs(a[1] - b[1]))
        for a, b in zip(points, points[1:], strict=False)
    )
    (x1, y1), (x2, y2) = points[0], points[-1]
    return max(abs(x1 - x2), abs(y1 - y2)) > max(_OUTLINE_GAP_MM, 3 * longest)


_OUTLINE_GAP_MM = 150  # a dense outline ends within a few points of its start


class OnYeediMapInfoV2(OnMapInfoV2):
    """``onMapInfo_V2`` as yeedi robots send it: the outline of every room.

    The message has no ``outlineVer`` field, which is how it is told apart from the
    Ecovacs one (left to deebot-client, the registry of messages being shared with it).
    """

    @classmethod
    def _handle_body_data_dict(
        cls, event_bus: EventBus, data: dict[str, Any]
    ) -> HandlingResult:
        if "outlineVer" in data or not data.get("info"):
            return super()._handle_body_data_dict(event_bus, data)
        if data.get("using") == 0:  # a map the robot is not using
            return HandlingResult.success()
        try:
            outlines = _room_outlines(data["info"])
        except (ValueError, TypeError, IndexError):
            return HandlingResult.analyse()
        for room_id, coordinates in outlines.items():
            event_bus.notify(MapSubsetEvent(room_id, MapSetType.ROOMS, coordinates))
        return HandlingResult.success()


class EmptyDustbin(ExecuteCommand):
    """Empty the dustbin into the station (yeedi vac station, class mnx7f4).

    This robot does not know ``stationAction``: emptying is ``setAutoEmpty`` with
    ``act: start``.
    """

    NAME = "setAutoEmpty"

    def __init__(self, _action: StationAction) -> None:
        super().__init__({"act": "start"})


class UseMap(ExecuteCommand):
    """Make a saved map the active one (robots that keep several floors).

    Not in deebot-client: ``setCachedMapInfo`` with ``act: use``, as the yeedi and
    Ecovacs apps send it.
    """

    NAME = "setCachedMapInfo"

    def __init__(self, map_id: str) -> None:
        super().__init__({"act": "use", "mid": str(map_id)})


# A robot answers ``{"code": 20003, "msg": "rcp not support"}`` to a command it does not
# know. The commands below then run their fallback instead, so a model declared on a
# best-effort basis adapts by itself (seen on the M16 Infinity for ``clean``).
_NOT_SUPPORTED = 20003


_UNKNOWN_TYPE = 20011  # a clean_V2 content type the robot does not know


def _not_supported(
    response: dict[str, Any], codes: tuple[int, ...] = (_NOT_SUPPORTED,)
) -> bool:
    if response.get("ret") != "ok":
        return False
    resp = response.get("resp", response)
    body = resp.get("body") if isinstance(resp, dict) else None
    return isinstance(body, dict) and body.get("code") in codes


class _WithFallback:
    """Mixin, before an ``ExecuteCommand``: run ``_fallback()`` when the robot does not
    support the command."""

    NAME: str
    _FALLBACK_CODES: tuple[int, ...] = (_NOT_SUPPORTED,)

    def _fallback(self) -> Command | None:
        raise NotImplementedError

    @classmethod
    def _handle_body(cls, event_bus: EventBus, body: dict[str, Any]) -> HandlingResult:
        if body.get("code") in cls._FALLBACK_CODES:
            _LOGGER.debug('"%s" not supported by the robot, using the fallback', cls.NAME)
            return HandlingResult(HandlingState.FAILED)
        return super()._handle_body(event_bus, body)  # type: ignore[misc]

    def _handle_response(
        self, event_bus: EventBus, response: dict[str, Any]
    ) -> HandlingResult:
        result = super()._handle_response(event_bus, response)  # type: ignore[misc]
        if (
            result.state == HandlingState.FAILED
            and _not_supported(response, self._FALLBACK_CODES)
            and (fallback := self._fallback()) is not None
        ):
            # SUCCESS so that deebot-client runs the requested command.
            return HandlingResult(HandlingState.SUCCESS, requested_commands=[fallback])
        return result


class StationActionOrEmptyDustbin(_WithFallback, station_action.StationAction):
    """``stationAction``, or ``setAutoEmpty act:start`` (yeedi vac station way)."""

    def __init__(self, action: StationAction) -> None:
        super().__init__(action)
        self._action = action

    def _fallback(self) -> Command | None:
        # Only emptying has a known other way; washing or drying the mop has none.
        if self._action is _StationAction.EMPTY_DUSTBIN:
            return EmptyDustbin(self._action)
        return None


class CleanOrCleanV2(_WithFallback, Clean):
    """``clean``, or ``clean_V2`` on the robots that only know the latter."""

    def __init__(self, action: CleanAction) -> None:
        super().__init__(action)
        self._action = action

    def _fallback(self) -> Command:
        return CleanV2(self._action)


class CleanAreaOrCleanAreaV2(_WithFallback, CleanArea):
    """Area cleaning with ``clean``, or with ``clean_V2``."""

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        super().__init__(mode, area, cleanings)
        self._area_args = (mode, list(area), cleanings)

    def _fallback(self) -> Command:
        return CleanAreaV2(*self._area_args)


class CleanV2OrClean(_WithFallback, CleanV2):
    """``clean_V2`` first (recent robots), or ``clean`` (unknown models)."""

    def __init__(self, action: CleanAction) -> None:
        super().__init__(action)
        self._action = action

    def _fallback(self) -> Command:
        return Clean(self._action)


class CleanAreaV2OrCleanArea(_WithFallback, CleanAreaV2):
    """Area cleaning with ``clean_V2`` first, or with ``clean``."""

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        super().__init__(mode, area, cleanings)
        self._area_args = (mode, list(area), cleanings)

    def _fallback(self) -> Command:
        return CleanArea(*self._area_args)


class RoomsFreeCleanV2OrCleanArea(CleanAreaV2OrCleanArea):
    """Room cleaning as ``clean_V2`` ``freeClean``, or with ``clean``.

    The yeedi vac 2 pro (issue #9) accepts ``clean_V2`` with ``spotArea`` and cleans the
    whole house. Recent robots take the rooms as ``freeClean`` with one ``1,<room id>``
    pair per room, joined with ``;`` and cleaned in that order, as the app sends them
    (DeebotUniverse/client.py#1965). The number of passes follows the robot setting.
    """

    def _get_args(self, action: CleanAction) -> dict[str, Any]:
        args = super()._get_args(action)
        content = args.get("content", {})
        if content.get("type") == "spotArea":
            rooms = [r for r in str(content.get("value", "")).split(",") if r]
            content["type"] = "freeClean"
            content["value"] = ";".join(f"1,{room}" for room in rooms)
        return args


class PlanSpotAreaV2(CleanAreaV2OrCleanArea):
    """Room cleaning as ``clean_V2`` ``spotArea`` with the full payload of the app.

    The yeedi vac 2 pro (issue #9) cleans the whole house when it gets
    ``{"type": "spotArea", "value": "6"}`` alone, as deebot-client sends it, refuses
    ``freeClean`` ("unknow type") and ignores ``clean``. ecovacs-deebot.js, which also
    drives yeedi robots, sends ``count``, ``donotClean``, ``mode`` and
    ``router: "plan"`` with it. If the robot refuses this too, ``freeClean`` is tried,
    then ``clean``.
    """

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        self._cleanings = cleanings  # read by _get_args, during super().__init__
        super().__init__(mode, area, cleanings)

    def _get_args(self, action: CleanAction) -> dict[str, Any]:
        args = super()._get_args(action)
        content = args.get("content", {})
        if content.get("type") == "spotArea":
            content.setdefault("count", self._cleanings)
            content.setdefault("donotClean", "")
            args.setdefault("mode", "")
            args.setdefault("router", "plan")
        return args

    def _fallback(self) -> Command:
        mode = self._area_args[0]
        if getattr(mode, "value", mode) == "spotArea":
            return RoomsFreeCleanV2OrCleanArea(*self._area_args)
        return super()._fallback()


class SpotAreaOrFreeCleanV2(CleanAreaV2OrCleanArea):
    """Room cleaning as ``clean_V2`` ``spotArea``, then ``freeClean``, then ``clean``.

    For the robots built on recent Ecovacs (M12 Pro+, M16 Infinity, unknown models).
    ``spotArea`` is what deebot-client sends and stays first, so nothing changes where
    it works. Some recent robots refuse it (``20011 unknown type`` on a DEEBOT X12S,
    DeebotUniverse/client.py#1965) and only take the rooms as ``freeClean``: that
    refusal now leads to ``freeClean`` instead of the older ``clean``.
    """

    _FALLBACK_CODES = (_NOT_SUPPORTED, _UNKNOWN_TYPE)

    def _fallback(self) -> Command:
        mode = self._area_args[0]
        if getattr(mode, "value", mode) == "spotArea":
            return RoomsFreeCleanV2OrCleanArea(*self._area_args)
        return super()._fallback()


class GetLifeSpanOrEach(GetLifeSpan):
    """``getLifeSpan`` for several components, or one request per component.

    A robot rejects the whole request when it does not know one of the components:
    the yeedi M12 Pro+ (class 6801mm) answers ``{"code": 20004, "msg": "call
    ManipulateFavoriteMap service error"}`` to the twelve components of the DEEBOT
    T90 Omni sheet, because of ``dustBucket``, ``dustContainerFilter`` and
    ``heavyDutyCleaningSolution``, while it answers each of the nine others alone.
    Asking for the components one by one keeps the ones the robot knows; the others
    fail alone, quietly, and their entities stay unavailable.
    """

    def __init__(self, life_spans: list[LifeSpan] | tuple[LifeSpan, ...]) -> None:
        super().__init__(life_spans)
        self._life_spans = tuple(life_spans)

    def _handle_response(
        self, event_bus: EventBus, response: dict[str, Any]
    ) -> HandlingResult:
        resp = response.get("resp", response) if response.get("ret") == "ok" else None
        body = resp.get("body") if isinstance(resp, dict) else None
        code = body.get("code") if isinstance(body, dict) else None
        if code in (None, 0):
            return super()._handle_response(event_bus, response)
        if len(self._life_spans) > 1:
            _LOGGER.debug(
                "getLifeSpan refused (%s), asking for each component alone", code
            )
            # SUCCESS so that deebot-client runs the requested commands.
            return HandlingResult(
                HandlingState.SUCCESS,
                requested_commands=[GetLifeSpanOrEach([c]) for c in self._life_spans],
            )
        _LOGGER.debug(
            "Lifespan component %s not supported by the robot (%s)",
            self._life_spans[0].value,
            code,
        )
        return HandlingResult(HandlingState.FAILED)


class GetMapTraceOrInfo(GetMapTrace):
    """``getMapTrace`` that accepts the other answer of some yeedi robots.

    The yeedi vac 2 pro (issue #9) answers with ``info`` / ``infoSize`` instead of
    ``totalCount`` / ``traceValue``, which deebot-client cannot read (a warning on every
    map refresh). ha-yeedi draws the trace from the robot positions, not from this
    answer, so it is accepted and left aside.
    """

    @classmethod
    def _handle_body_data_dict(
        cls, event_bus: EventBus, data: dict[str, Any]
    ) -> HandlingResult:
        if "totalCount" not in data and "infoSize" in data:
            return HandlingResult.success()
        return super()._handle_body_data_dict(event_bus, data)
