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

from dataclasses import dataclass
from functools import partial
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from deebot_client.command import Command as _Command
from deebot_client.commands import StationAction as _StationAction
from deebot_client.commands.json import station_action
from deebot_client.commands.json.clean import (
    Clean,
    CleanArea,
    CleanAreaV2,
    CleanV2,
    GetCleanInfo,
)
from deebot_client.commands.json.common import (
    ExecuteCommand,
    JsonCommandWithMessageHandling,
)
from deebot_client.commands.json.life_span import GetLifeSpan
from deebot_client.commands.json.map import (
    GetMapSet,
    GetMapSetV2,
    GetMapSubSet,
    GetMapTrace,
    GetMinorMap,
)
from deebot_client.events import LifeSpan, MapSetType, RoomsEvent
from deebot_client.events.base import Event
from deebot_client.events.map import CachedMapInfoEvent, Map, MapSubsetEvent
from deebot_client.message import HandlingResult, HandlingState, MessageBodyDataDict
from deebot_client.messages.json.map import OnMapInfoV2
from deebot_client.messages.json.stats import ReportStats
from deebot_client.models import Room, CleanAction
from deebot_client.rs.map import RotationAngle
from deebot_client.rs.util import decompress_base64_data

if TYPE_CHECKING:
    from deebot_client.authentication import Authenticator
    from deebot_client.command import Command
    from deebot_client.commands import StationAction
    from deebot_client.event_bus import EventBus
    from deebot_client.models import ApiDeviceInfo, CleanMode

_LOGGER = logging.getLogger(__name__)


class GetMapInfoV2(JsonCommandWithMessageHandling, MessageBodyDataDict):
    """Get the current map id (Yeedi replacement for getCachedMapInfo)."""

    NAME = "getMapInfo_V2"

    def __init__(self, map_set: type[GetMapSet] = GetMapSet) -> None:
        super().__init__({"type": "0"})
        self._map_set = map_set  # the rooms are asked with it once the map id is known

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
                self._map_set(result.args["map_id"], MapSetType.ROOMS)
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


class GetYeediMapSetV2(GetMapSetV2):
    """``getMapSet_V2`` as the yeedi cube answers it (issue #15).

    Its rooms come as lists of 9 fields, ``[id, name, type, ..., x, y, ...]``, where
    deebot-client knows the 10-, 11- and 12-field forms of the DEEBOTs and otherwise
    asks for each room with ``getMapSubSet`` (which fails: no ``msid``). The name is
    the one given in the app; a room without one gets the name of its type (6 is a
    bathroom, 5 a kitchen...), as deebot-client does for the older robots. The
    outlines come with ``onMapInfo_V2``, read by ``OnYeediMapInfoV2``.
    """

    NAME = "getMapSet_V2"

    @classmethod
    def _handle_rooms_subsets(
        cls,
        event_bus: EventBus,
        data: dict[str, Any],
        subsets: list[list[str]],
        map_id: str,
    ) -> HandlingResult:
        if not subsets or len(subsets[0]) != 9:
            return super()._handle_rooms_subsets(event_bus, data, subsets, map_id)
        rooms = []
        for subset in subsets:
            name = str(subset[1] or "").strip()
            if not name:
                try:
                    name = GetMapSubSet._ROOM_NUM_TO_NAME.get(int(subset[2]), "")  # noqa: SLF001
                except (TypeError, ValueError):
                    name = ""
            rooms.append(Room(name, int(subset[0]), ""))
        event_bus.notify(RoomsEvent(map_id, rooms))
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


def _no_answer(response: dict[str, Any]) -> bool:
    """``{"ret": "ok", "resp": None}``: the cloud relayed the command, the robot sent
    nothing back. The yeedi cube (6r6dbt, issue #15) answers so to every command it
    does not know (getMapSet, getMajorMap, stationAction), where other robots refuse
    with a code: taken as "not supported", so that the fallbacks run there too.
    """
    return response.get("ret") == "ok" and "resp" in response and response["resp"] is None


def _not_supported(
    response: dict[str, Any], codes: tuple[int, ...] = (_NOT_SUPPORTED,)
) -> bool:
    if response.get("ret") != "ok":
        return False
    if _no_answer(response):
        return True
    resp = response.get("resp", response)
    body = resp.get("body") if isinstance(resp, dict) else None
    return isinstance(body, dict) and body.get("code") in codes


def fallback_was_used(response: dict[str, Any] | None) -> bool:
    """Did the robot answer that it does not know the command (its fallback then ran)?"""
    return bool(response) and _not_supported(response, (_NOT_SUPPORTED, _UNKNOWN_TYPE))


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
        if _no_answer(response):
            # Nothing for deebot-client to parse (it would log an error): the robot
            # does not know the command, the fallback is what it needs.
            result = HandlingResult(HandlingState.FAILED)
            _LOGGER.debug('"%s": no answer from the robot, using the fallback', self.NAME)
        else:
            result = super()._handle_response(event_bus, response)  # type: ignore[misc]
        if (
            result.state == HandlingState.FAILED
            and _not_supported(response, self._FALLBACK_CODES)
            and (fallback := self._fallback()) is not None
        ):
            if getattr(self, "_as_sent", False):
                as_sent(fallback)  # type: ignore[arg-type]
            # SUCCESS so that deebot-client runs the requested command.
            return HandlingResult(HandlingState.SUCCESS, requested_commands=[fallback])
        return result


class GetMapSetOrV2(_WithFallback, GetMapSet):
    """``getMapSet``, or ``getMapSet_V2`` when the robot leaves it unanswered.

    For the yeedi declared on a best-effort basis: the cube (issue #15) left
    ``getMapSet`` unanswered and only gave its rooms to ``getMapSet_V2``. The robots
    that answer ``getMapSet`` (vac max, vac station, vac 2 pro) are not affected.
    """

    def __init__(self, mid: str, type: MapSetType | str = MapSetType.ROOMS) -> None:  # noqa: A002
        super().__init__(mid, type)
        self._mid, self._type = mid, type

    def _fallback(self) -> Command:
        return GetYeediMapSetV2(self._mid, self._type)


def as_sent[C: Clean](command: C) -> C:
    """The cleaning command with its action kept as given (fallbacks included).

    deebot-client swaps the action from the robot's last state: ``resume`` becomes
    ``start`` when the robot is not paused. A robot sent back to its dock in the middle
    of a job keeps it paused while it reports being docked, and only ``resume`` carries
    on with it.
    """
    command._execute = partial(_Command._execute, command)  # type: ignore[method-assign]
    command._as_sent = True  # type: ignore[attr-defined]
    return command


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


class _NewJob:
    """Mixin, first in the bases of an area cleaning: a new job, never a resume.

    deebot-client sends ``resume`` instead of ``start`` while the robot is paused, and
    the rooms or the zone are dropped: the robot carried on with its paused job instead
    (issue #9: one room asked, the two rooms of the job before cleaned). The vacuum
    stops the paused job first (``YeediVacuum._start_job``), then this starts the new one.
    """

    async def _execute(
        self,
        authenticator: Authenticator,
        device_info: ApiDeviceInfo,
        event_bus: EventBus,
    ) -> tuple[HandlingResult, dict[str, Any]]:
        # Clean._execute is the one that swaps start for resume: skip it.
        return await super(Clean, self)._execute(  # type: ignore[misc]
            authenticator, device_info, event_bus
        )


class _CleanArea(_NewJob, CleanArea):
    """``clean`` area cleaning, as a new job."""


class _Passes:
    """Mixin for the ``clean_V2`` area cleanings: two passes sent as ``count``.

    deebot-client leaves the number of passes out of ``spotArea`` and ``customArea``
    (the robot then cleans once); the app sends it as ``count``. Only added for more
    than one pass, so a single pass is sent as before.
    """

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        self._passes = cleanings  # read by _get_args, during super().__init__
        super().__init__(mode, area, cleanings)  # type: ignore[call-arg]

    def _get_args(self, action: CleanAction) -> dict[str, Any]:
        args = super()._get_args(action)  # type: ignore[misc]
        content = args.get("content")
        if (
            action is CleanAction.START
            and isinstance(content, dict)
            and content.get("type") in ("spotArea", "customArea")
            and getattr(self, "_passes", 1) > 1
        ):
            content["count"] = self._passes
        return args


class _CleanAreaV2(_NewJob, _Passes, CleanAreaV2):
    """``clean_V2`` area cleaning, as a new job."""


class CleanOrCleanV2(_WithFallback, Clean):
    """``clean``, or ``clean_V2`` on the robots that only know the latter."""

    def __init__(self, action: CleanAction) -> None:
        super().__init__(action)
        self._action = action

    def _fallback(self) -> Command:
        return CleanV2(self._action)


class CleanAreaOrCleanAreaV2(_NewJob, _WithFallback, CleanArea):
    """Area cleaning with ``clean``, or with ``clean_V2``."""

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        super().__init__(mode, area, cleanings)
        self._area_args = (mode, list(area), cleanings)

    def _fallback(self) -> Command:
        return _CleanAreaV2(*self._area_args)


class _BareCleanV2OrClean(_WithFallback, CleanV2):
    """Stop, pause or resume as ``clean_V2`` with the action alone, or with ``clean``.

    deebot-client adds ``content: {"type": ""}``; ecovacs-deebot.js sends the action
    alone, and a robot that checks the type (the vac 2 pro answers "unknow type" to a
    type it does not know) may only take that.
    """

    _FALLBACK_CODES = (_NOT_SUPPORTED, _UNKNOWN_TYPE)

    def __init__(self, action: CleanAction) -> None:
        super().__init__(action)
        self._action = action

    def _get_args(self, action: CleanAction) -> dict[str, Any]:
        args = super()._get_args(action)
        if action is not CleanAction.START:
            args.pop("content", None)
        return args

    def _fallback(self) -> Command:
        return Clean(self._action)


class CleanV2OrClean(_WithFallback, CleanV2):
    """``clean_V2`` first (recent robots), or ``clean`` (unknown models).

    A stop, pause or resume refused as deebot-client words it is sent again with the
    action alone (``_BareCleanV2OrClean``) before falling back to ``clean``.
    """

    _FALLBACK_CODES = (_NOT_SUPPORTED, _UNKNOWN_TYPE)

    def __init__(self, action: CleanAction) -> None:
        super().__init__(action)
        self._action = action

    def _fallback(self) -> Command:
        if self._action is CleanAction.START:
            return Clean(self._action)
        return _BareCleanV2OrClean(self._action)


class CleanAreaV2OrCleanArea(_NewJob, _Passes, _WithFallback, CleanAreaV2):
    """Area cleaning with ``clean_V2`` first, or with ``clean``."""

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        super().__init__(mode, area, cleanings)
        self._area_args = (mode, list(area), cleanings)

    def _fallback(self) -> Command:
        return _CleanArea(*self._area_args)


class RoomsFreeCleanV2OrCleanArea(CleanAreaV2OrCleanArea):
    """Room cleaning as ``clean_V2`` ``freeClean``, or with ``clean``.

    The yeedi vac 2 pro (issue #9) accepts ``clean_V2`` with ``spotArea`` and cleans the
    whole house. Recent robots take the rooms as ``freeClean`` with one ``1,<room id>``
    pair per room, joined with ``;`` and cleaned in that order, as the app sends them
    (DeebotUniverse/client.py#1965). The number of passes comes first in each pair.
    """

    def _get_args(self, action: CleanAction) -> dict[str, Any]:
        args = super()._get_args(action)
        content = args.get("content", {})
        if content.get("type") == "spotArea":
            rooms = [r for r in str(content.get("value", "")).split(",") if r]
            passes = getattr(self, "_passes", 1)
            content.pop("count", None)
            content["type"] = "freeClean"
            content["value"] = ";".join(f"{passes},{room}" for room in rooms)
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


class _EmptyBodyAccepted:
    """Mixin: a message with an empty body says nothing, and is left aside.

    The yeedi vac station (class mnx7f4, firmware 1.2.9) pushes ``getMinorMap`` and
    ``getMapSubSet`` with ``"body": {}`` at the end of a cleaning, which deebot-client
    logged as a bug. A body with a code or data is still read by deebot-client.
    """

    @classmethod
    def _handle_body(cls, event_bus: EventBus, body: dict[str, Any]) -> HandlingResult:
        if not body:
            return HandlingResult.success()
        return super()._handle_body(event_bus, body)


class PushedMinorMap(_EmptyBodyAccepted, GetMinorMap):
    """``getMinorMap`` as the robot pushes it, sometimes with nothing in it."""


class PushedMapSubSet(_EmptyBodyAccepted, GetMapSubSet):
    """``getMapSubSet`` as the robot pushes it, sometimes with nothing in it."""


class PushedLifeSpan(GetLifeSpan):
    """``getLifeSpan`` as the robot pushes it, sometimes as a refusal.

    The yeedi vac station (class mnx7f4, firmware 1.2.9) pushes ``{"code": 20003,
    "msg": "wbHeap do not support"}``, for a component it does not have and that
    ha-yeedi does not ask it for. deebot-client logged it as a bug. A body with data,
    or without an error code, is still read by deebot-client.
    """

    @classmethod
    def _handle_body(cls, event_bus: EventBus, body: dict[str, Any]) -> HandlingResult:
        if "data" not in body and body.get("code") not in (None, 0):
            _LOGGER.debug("Pushed getLifeSpan is a refusal, left aside: %s", body)
            return HandlingResult(HandlingState.FAILED)
        return super()._handle_body(event_bus, body)


class YeediReportStats(ReportStats):
    """``reportStats`` of the robots that give no cleaning id (``cid``).

    The yeedi vac station (class mnx7f4, firmware 1.2.9) leaves ``cid`` out, which
    deebot-client requires (``KeyError: 'cid'``, the report was lost). The start time
    of the cleaning, which it does send, tells one cleaning from another as well.
    """

    @classmethod
    def _handle_body_data_dict(
        cls, event_bus: EventBus, data: dict[str, Any]
    ) -> HandlingResult:
        if "cid" not in data:
            data = {**data, "cid": str(data.get("start", ""))}
        return super()._handle_body_data_dict(event_bus, data)


@dataclass(frozen=True)
class CleanJobEvent(Event):
    """The cleaning job the robot reports in its clean info.

    ``active`` is False when the robot has no job. ``kind`` is the robot's own type
    (``auto``, ``spotArea``, ``freeClean``, ``customArea``...), ``rooms`` and ``zones``
    what it is cleaning, when it says so, and ``motion`` its ``motionState``
    (``working``, ``pause``, ``goCharging``...). A paused job stays the robot's job,
    also once it is back on its dock: its next start carries on with it.
    """

    active: bool
    kind: str | None = None
    motion: str | None = None
    rooms: tuple[int, ...] = ()
    zones: tuple[tuple[float, ...], ...] = ()


_INT = re.compile(r"-?\d+")


def clean_job(data: Any) -> CleanJobEvent | None:
    """Read the job from a ``getCleanInfo``/``getCleanInfo_V2`` answer (or push).

    Older robots give ``cleanState: {"type": "spotArea", "content": "2,3"}``, recent
    ones ``cleanState: {"content": {"type": "spotArea", "value": "2,3"}}`` (or the type
    in ``content.subContent``). ``freeClean`` lists ``<passes>,<room>`` pairs joined with
    ``;``, ``customArea`` the corners of each zone, in millimetres.
    """
    if not isinstance(data, dict) or "state" not in data:
        return None
    if data.get("state") not in ("clean", "washing"):
        return CleanJobEvent(active=False)
    clean_state = data.get("cleanState")
    if not isinstance(clean_state, dict):
        clean_state = {}
    kind = clean_state.get("type")
    value: Any = None
    content = clean_state.get("content")
    if isinstance(content, dict):
        sub = content.get("subContent")
        sub = sub if isinstance(sub, dict) else {}
        kind = content.get("type") or sub.get("type") or kind
        value = content.get("value", sub.get("value"))
    elif content not in (None, ""):
        value = content
    text = "" if value is None else str(value)
    rooms: list[int] = []
    zones: list[tuple[float, ...]] = []
    if kind == "spotArea":
        rooms = [int(r) for r in _INT.findall(text)]
    elif kind == "freeClean":
        for item in text.split(";"):
            rooms += [int(r) for r in _INT.findall(item)[1:]]  # the passes come first
    elif kind == "customArea":
        for item in text.split(";"):
            try:
                corners = tuple(float(v) for v in item.split(","))
            except ValueError:
                continue
            if len(corners) == 4:
                zones.append(corners)
    motion = clean_state.get("motionState")
    return CleanJobEvent(
        active=True,
        kind=kind if isinstance(kind, str) else None,
        motion=motion if isinstance(motion, str) else None,
        rooms=tuple(rooms),
        zones=tuple(zones),
    )


def notify_clean_job(event_bus: EventBus, data: Any) -> None:
    """Tell the job read from a clean info; never in the way of the state itself."""
    try:
        if (job := clean_job(data)) is not None:
            event_bus.notify(job)
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Could not read the cleaning job from %s", data, exc_info=True)


class GetCleanInfoJob(_WithFallback, GetCleanInfo):
    """``getCleanInfo``, which also tells the job (``CleanJobEvent``).

    A robot that only knows ``getCleanInfo_V2`` gets that one instead.
    """

    def __init__(self, *, fallback: bool = True) -> None:
        super().__init__()
        self._with_fallback = fallback

    @classmethod
    def _handle_body_data_dict(
        cls, event_bus: EventBus, data: dict[str, Any]
    ) -> HandlingResult:
        result = super()._handle_body_data_dict(event_bus, data)
        notify_clean_job(event_bus, data)
        return result

    def _fallback(self) -> Command | None:
        return GetCleanInfoV2Job(fallback=False) if self._with_fallback else None


class GetCleanInfoV2Job(GetCleanInfoJob):
    """``getCleanInfo_V2`` (recent robots), or ``getCleanInfo``; also tells the job."""

    NAME = "getCleanInfo_V2"

    def _fallback(self) -> Command | None:
        return GetCleanInfoJob(fallback=False) if self._with_fallback else None
