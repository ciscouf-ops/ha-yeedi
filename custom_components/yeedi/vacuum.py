"""Vacuum entity for Yeedi robots."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
import time
from typing import TYPE_CHECKING, Any

from deebot_client.capabilities import Capabilities, DeviceType
from deebot_client.device import Device
from deebot_client.events import (
    CachedMapInfoEvent,
    ErrorEvent,
    RoomsEvent,
    StateEvent,
)
from deebot_client.events.map import Map
from deebot_client.models import CleanAction, CleanMode, State

from homeassistant.components.vacuum import (
    Segment,
    StateVacuumEntity,
    StateVacuumEntityDescription,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
import voluptuous as vol
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util, slugify

from .commands import CleanJobEvent, GetMapInfoV2, as_sent, fallback_was_used
from .const import DOMAIN, PROBLEM_CODES, RESUME_PAUSED_HOURS
from .controller import YeediConfigEntry
from .entity import YeediEntity
from .map_data import YeediMapData, area_names
from .suction import YeediSuction

_LOGGER = logging.getLogger(__name__)
_SEGMENTS_SEPARATOR = "_"


def _map_of(segment_id: str) -> str:
    """The map id of a segment id "<map id>_<room id>"."""
    return segment_id.rpartition(_SEGMENTS_SEPARATOR)[0]


ATTR_ROOMS = "rooms"
ATTR_ERROR = "error"
ATTR_START_REFUSED = "start_refused"
EVENT_START_REFUSED = f"{DOMAIN}_start_refused"
# An error the robot reports this soon after a start is its refusal to start (a missing
# dustbin lasts a second, then the robot is "docked" again as if nothing was asked).
_REFUSED_WITHIN_S = 20.0
# A start the robot answers "ok" to and then ignores (the vac 2 pro with ``clean``,
# issue #9): with no cleaning, no error and no refusal after this long, the robot is
# asked where it stands, and a little later the start is sent the other way.
_IGNORED_AFTER_S = 20.0
_IGNORED_GRACE_S = 5.0
_STARTED = (
    VacuumActivity.CLEANING,
    VacuumActivity.PAUSED,
    VacuumActivity.RETURNING,
    VacuumActivity.ERROR,
)
ATTR_CLEANINGS = "cleanings"
ATTR_ZONE = "zone"
SERVICE_CLEAN_ROOMS = "clean_rooms"
SERVICE_CLEAN_ZONE = "clean_zone"
MIN_ZONE_SIDE_M = 1.0  # the robot does a thinner zone in one straight line
# A job the robot has (cleaning, paused, on its way back) is stopped before a new room
# or zone cleaning; the new one is sent once the robot says it stopped, or after this.
_STOP_WAIT_S = 3.0
_STOP_POLL_S = 0.2
_JOB_STATES = (State.CLEANING, State.PAUSED, State.RETURNING)


def _other_way(command: Any) -> Any:
    """The same cleaning sent the other way (clean_V2 for clean, or back), if any."""
    fallback = getattr(command, "_fallback", None)
    if not callable(fallback):
        return None
    try:
        return fallback()
    except NotImplementedError:
        return None


def _passes(params: dict[str, Any]) -> int:
    """Passes asked through ``vacuum.send_command``: 1 or 2, as the actions accept."""
    try:
        return min(2, max(1, int(params.get("cleanings", 1))))
    except (TypeError, ValueError):
        return 1


def _min_side(a: float, b: float, minimum: float) -> tuple[float, float]:
    """Return (low, high), widened around the middle to at least `minimum`."""
    low, high = min(a, b), max(a, b)
    if high - low >= minimum:
        return low, high
    mid = (low + high) / 2
    return mid - minimum / 2, mid + minimum / 2

_CLEANINGS = vol.All(vol.Coerce(int), vol.Range(min=1, max=2))
CLEAN_ROOMS_SCHEMA = {
    vol.Required(ATTR_ROOMS): vol.All(cv.ensure_list, [vol.Any(cv.positive_int, cv.string)]),
    vol.Optional(ATTR_CLEANINGS, default=1): _CLEANINGS,
}
CLEAN_ZONE_SCHEMA = {
    vol.Required(ATTR_ZONE): vol.All(
        cv.ensure_list, [vol.Coerce(float)], vol.Length(min=4, max=4)
    ),
    vol.Optional(ATTR_CLEANINGS, default=1): _CLEANINGS,
}

_STATE_TO_ACTIVITY = {
    State.IDLE: VacuumActivity.IDLE,
    State.CLEANING: VacuumActivity.CLEANING,
    State.RETURNING: VacuumActivity.RETURNING,
    State.DOCKED: VacuumActivity.DOCKED,
    State.ERROR: VacuumActivity.ERROR,
    State.PAUSED: VacuumActivity.PAUSED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YeediConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the vacuums and their actions."""
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_CLEAN_ROOMS, CLEAN_ROOMS_SCHEMA, "async_clean_rooms"
    )
    platform.async_register_entity_service(
        SERVICE_CLEAN_ZONE, CLEAN_ZONE_SCHEMA, "async_clean_zone"
    )
    controller = entry.runtime_data
    async_add_entities(
        YeediVacuum(
            device,
            controller.suction[device.device_info["did"]],
            controller.map_data.get(device.device_info["did"]),
        )
        for device in controller.devices
        if device.capabilities.device_type is DeviceType.VACUUM
    )


class YeediVacuum(YeediEntity[Capabilities], StateVacuumEntity, RestoreEntity):
    """A Yeedi robot vacuum."""

    _unrecorded_attributes = frozenset({ATTR_ROOMS})
    _attr_supported_features = (
        VacuumEntityFeature.PAUSE
        | VacuumEntityFeature.STOP
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.SEND_COMMAND
        | VacuumEntityFeature.LOCATE
        | VacuumEntityFeature.STATE
        | VacuumEntityFeature.START
    )
    entity_description = StateVacuumEntityDescription(
        key="vacuum", translation_key="vacuum", name=None
    )

    def __init__(
        self,
        device: Device,
        suction: YeediSuction,
        map_data: YeediMapData | None = None,
    ) -> None:
        """Initialize the vacuum."""
        super().__init__(device, device.capabilities)
        self._suction = suction
        self._map_data = map_data
        self._rooms: RoomsEvent | None = None
        self._maps: dict[str, Map] = {}
        self._job: CleanJobEvent | None = None
        self._error: str | None = None
        self._error_check: float | None = None
        self._start_asked: float | None = None
        self._refused: dict[str, Any] | None = None
        # Following a start: did the robot react, the task that checks it, and whether
        # this robot only starts the other way (clean_V2 instead of clean, or back).
        self._start_seen = False
        self._start_watch: asyncio.Task[None] | None = None
        self._other_way = False
        if suction.supported:
            self._attr_supported_features |= VacuumEntityFeature.FAN_SPEED
            self._attr_fan_speed_list = suction.options
        if self._capability.map and self._capability.clean.action.area:
            self._attr_supported_features |= VacuumEntityFeature.CLEAN_AREA

    async def async_added_to_hass(self) -> None:
        """Subscribe to the robot's events."""
        await super().async_added_to_hass()

        # The robot does not report the mop-only setting: keep the last one set from HA.
        if (last := await self.async_get_last_state()) is not None:
            self._suction.restore(last.attributes.get("fan_speed"))

        async def on_state(event: StateEvent) -> None:
            activity = _STATE_TO_ACTIVITY[event.state]
            # A robot charging on its dock answers the clean info with an "alert" when
            # its last cleaning ended on one (no error code): it is docked, not in error.
            # A real error (code != 0) still shows, through on_error below.
            if (
                activity == VacuumActivity.ERROR
                and self._error is None
                and self._attr_activity == VacuumActivity.DOCKED
            ):
                return
            # At start-up the last state the robot sent comes back first: an "alert"
            # with no error code says nothing about the dock, so ask the robot again
            # (charge state first). Not more than once every 5 minutes.
            if (
                activity == VacuumActivity.ERROR
                and self._error is None
                and (self._error_check is None or time.monotonic() - self._error_check > 300)
            ):
                self._error_check = time.monotonic()
                self._device.events.request_refresh(self._capability.state.event)
            if activity in _STARTED:
                self._start_seen = True
            if activity == VacuumActivity.CLEANING:
                self._refused = None  # it started after all
            self._attr_activity = activity
            self.async_write_ha_state()

        self._subscribe(self._capability.state.event, on_state)

        async def on_error(event: ErrorEvent) -> None:
            # Recent robots also report what is not a problem through this event
            # ("cleaning complete", "position updated"...): not an error, nor a refusal.
            problem = PROBLEM_CODES.get(event.code, "other") if event.code else "none"
            self._error = event.description if problem != "none" else None
            if problem != "none":
                self._start_seen = True
                self._attr_activity = VacuumActivity.ERROR
                asked, self._start_asked = self._start_asked, None
                if asked is not None and time.monotonic() - asked < _REFUSED_WITHIN_S:
                    # The robot refused to start: keep why, the error itself is gone
                    # within a second.
                    self._refused = {
                        "problem": problem,
                        "code": event.code,
                        "at": dt_util.utcnow().isoformat(),
                    }
                    self.hass.bus.async_fire(
                        EVENT_START_REFUSED,
                        {"entity_id": self.entity_id, **self._refused},
                    )
            elif self._attr_activity is VacuumActivity.ERROR:
                # The error is over (a start refused for a missing dustbin lasts a
                # second): ask the robot where it stands, instead of staying in error
                # until its next report.
                self._device.events.request_refresh(self._capability.state.event)
            self.async_write_ha_state()

        self._subscribe(self._capability.error.event, on_error)

        async def on_job(event: CleanJobEvent) -> None:
            self._job = event

        self._subscribe(CleanJobEvent, on_job)

        if self._suction.supported:

            @callback
            def on_suction() -> None:
                self._attr_fan_speed = self._suction.current
                self.async_write_ha_state()

            self.async_on_remove(self._suction.add_listener(on_suction))
            self._attr_fan_speed = self._suction.current

        if map_caps := self._capability.map:

            async def on_rooms(event: RoomsEvent) -> None:
                self._rooms = event
                self._check_segments_changed()
                self.async_write_ha_state()

            self._subscribe(map_caps.rooms.event, on_rooms)

            async def on_map_info(event: CachedMapInfoEvent) -> None:
                # By text, as in the segment ids, whatever type the robot sent.
                self._maps = {str(m.id): m for m in event.maps}
                self._check_segments_changed()

            self._subscribe(map_caps.cached_info.event, on_map_info)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Expose rooms and the current error."""
        rooms: dict[str, Any] = {}
        if self._rooms is not None:
            for room in self._rooms.rooms:
                key = slugify(room.name) or f"room_{room.id}"
                if key in rooms:
                    current = rooms[key]
                    rooms[key] = (current if isinstance(current, list) else [current]) + [room.id]
                else:
                    rooms[key] = room.id
        return {
            ATTR_ROOMS: rooms,
            ATTR_ERROR: self._error,
            # Why the robot refused the last start (problem, code, at), until it starts.
            ATTR_START_REFUSED: self._refused,
        }

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        """Set the suction power, or mop only (vacuum motor off)."""
        await self._suction.async_set(fan_speed)

    async def async_return_to_base(self, **kwargs: Any) -> None:
        """Return to the dock."""
        self._unwatch_start()
        await self._device.execute_command(self._capability.charge.execute())

    async def async_stop(self, **kwargs: Any) -> None:
        """Stop cleaning."""
        self._unwatch_start()
        await self._clean_command(CleanAction.STOP)

    async def async_pause(self) -> None:
        """Pause cleaning."""
        self._unwatch_start()
        await self._clean_command(CleanAction.PAUSE)

    async def async_start(self) -> None:
        """Start (or resume) cleaning.

        A job the robot keeps paused while it reports being docked (sent back in the
        middle of it) is resumed as well, for a few hours: a robot keeps such a job for
        days, and a start the next day is meant as a new cleaning of the whole home,
        not the end of an old one.
        """
        if self._attr_activity is VacuumActivity.PAUSED:
            await self._clean_command(CleanAction.RESUME)
        elif self._job_paused() and self._paused_job_is_old():
            self._plan(None)
            await self._start_job(self._capability.clean.action.command(CleanAction.START))
        elif self._job_paused():
            self._starting()
            await self._device.execute_command(
                as_sent(self._capability.clean.action.command(CleanAction.RESUME))
            )
        else:
            self._plan(None)
            await self._clean_command(CleanAction.START)

    async def _resume(self) -> None:
        """Carry on with the robot's paused job, whatever its age; a start without one."""
        if self._attr_activity is VacuumActivity.PAUSED:
            await self._clean_command(CleanAction.RESUME)
        elif self._job_paused():
            self._starting()
            await self._device.execute_command(
                as_sent(self._capability.clean.action.command(CleanAction.RESUME))
            )
        else:
            await self.async_start()

    def _plan(self, rooms: list[int] | None) -> None:
        """Tell the map what the next cleaning covers (for the progress estimate)."""
        if self._map_data is not None:
            self._map_data.set_plan(rooms)

    async def _clean_command(self, action: CleanAction) -> None:
        command = self._capability.clean.action.command(action)
        if action is CleanAction.START:
            await self._send_start(command)
            return
        if action is CleanAction.RESUME:
            self._starting()
        await self._device.execute_command(command)

    def _starting(self) -> None:
        """A start is being sent: an error right after it is the robot's refusal."""
        self._start_asked = time.monotonic()
        self._refused = None
        self._start_seen = False

    async def _send_start(self, command: Any) -> None:
        """Send a new cleaning, and check that the robot does start.

        Some robots answer "ok" and stay where they are (the vac 2 pro with ``clean``,
        issue #9). The model table sends them the right command first, but it cannot
        know every model and firmware: a start that is accepted and followed by nothing
        (no cleaning, no error) is sent again the other way, once.
        """
        self._unwatch_start()
        if self._other_way and (other := _other_way(command)) is not None:
            command = other  # what made this robot start last time
        self._starting()
        response = await self._device.execute_command(command)
        # Nothing to check when the command did not reach the robot, nor when the robot
        # said it does not know it: the other way has just been sent then.
        if response and not fallback_was_used(response) and _other_way(command) is not None:
            self._start_watch = asyncio.get_running_loop().create_task(
                self._retry_ignored_start(command)
            )

    def _unwatch_start(self) -> None:
        if self._start_watch is not None:
            self._start_watch.cancel()
            self._start_watch = None

    def _start_ignored(self) -> bool:
        """Accepted, and then nothing: no cleaning, no error, no refusal."""
        return (
            not self._start_seen
            and self._refused is None
            and self._error is None
            and self._attr_activity in (VacuumActivity.DOCKED, VacuumActivity.IDLE)
            # A job the robot reports (getting ready, washing its mop) is a start.
            and not (self._job is not None and self._job.active)
        )

    async def _retry_ignored_start(self, command: Any) -> None:
        try:
            await self._check_ignored_start(command)
        except Exception:  # noqa: BLE001 - a check, never in the way of the robot
            _LOGGER.debug("Could not check that the robot started", exc_info=True)

    async def _check_ignored_start(self, command: Any) -> None:
        await asyncio.sleep(_IGNORED_AFTER_S)
        if not self._start_ignored():
            return
        # Its state may only have been missed: ask the robot before sending anything.
        self._device.events.request_refresh(self._capability.state.event)
        await asyncio.sleep(_IGNORED_GRACE_S)
        if not self._start_ignored() or (other := _other_way(command)) is None:
            return
        _LOGGER.debug(
            'The robot answered "ok" to %s and did not start: sending %s instead',
            command.NAME,
            other.NAME,
        )
        self._starting()
        await self._device.execute_command(other)
        await asyncio.sleep(_IGNORED_AFTER_S)
        if self._attr_activity is VacuumActivity.CLEANING:
            self._other_way = True  # until Home Assistant restarts
            # Worth a line in the log only now: a robot that stays put both ways had its
            # own reason (mop only without the mop plate...), not a wrong command.
            _LOGGER.warning(
                'The robot answered "ok" to %s without starting, and started with %s.'
                " Please report it with the model of the robot at"
                " https://github.com/ciscouf-ops/ha-yeedi/issues",
                command.NAME,
                other.NAME,
            )

    async def async_will_remove_from_hass(self) -> None:
        """Stop following a start."""
        self._unwatch_start()
        await super().async_will_remove_from_hass()

    def _job_paused(self) -> bool:
        """Does the robot report a paused job (on its dock, or wherever it stopped)?"""
        return (
            self._job is not None and self._job.active and self._job.motion == "pause"
        )

    def _paused_job_is_old(self) -> bool:
        """Was the job paused too long ago to carry on with it (when that is known)?"""
        since = self._map_data.job_paused_since if self._map_data is not None else None
        return since is not None and time.time() - since > RESUME_PAUSED_HOURS * 3600

    def _has_job(self) -> bool:
        """Does the robot have a job: cleaning, paused, going back, or paused on its dock?"""
        state = self._device.events.get_last_event(StateEvent)
        if state is not None and state.state in _JOB_STATES:
            return True
        # Docked or idle with a job the robot still reports: a paused one. A job it
        # reports as "working" while docked is an old report, not a job.
        return (
            self._job is not None and self._job.active and self._job.motion != "working"
        )

    async def _start_job(self, command: Any) -> None:
        """Start a room or zone cleaning as a new job.

        A robot keeps a paused job (also once sent back to its dock) and a start carries
        on with it (issue #9: one room asked, the two rooms of the job before cleaned).
        Its job is stopped first, as the app ends the current task before a new one.
        """
        if self._has_job():
            _LOGGER.debug("Stopping the robot's current job before the new one")
            await self._clean_command(CleanAction.STOP)
            self._device.events.request_refresh(StateEvent)
            deadline = time.monotonic() + _STOP_WAIT_S
            while self._has_job() and time.monotonic() < deadline:
                await asyncio.sleep(_STOP_POLL_S)
        await self._send_start(command)

    async def async_locate(self, **kwargs: Any) -> None:
        """Make the robot play a sound."""
        await self._device.execute_command(self._capability.play_sound.execute())

    async def async_send_command(
        self,
        command: str,
        params: dict[str, Any] | list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Send a command: spot_area (rooms), custom_area (coordinates) or raw."""
        if params is None:
            params = {}
        elif isinstance(params, list):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="params_dict"
            )
        if command == "resume":
            # The card's "Resume": carry on with the paused job, however old it is.
            await self._resume()
            return
        area = self._capability.clean.action.area
        if command in ("spot_area", "custom_area"):
            if area is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="area_not_supported"
                )
            if command == "spot_area":
                rooms = params.get("rooms")
                if rooms is None:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="rooms_required"
                    )
                if not isinstance(rooms, list):
                    rooms = str(rooms).split(",")
                room_ids = [int(r) for r in rooms if str(r).strip().lstrip("-").isdigit()]
                if not room_ids:  # an empty list would clean the whole home
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="rooms_required"
                    )
                self._plan(room_ids)
                # CleanArea joins the list itself: never hand it a string.
                await self._start_job(
                    area(CleanMode.SPOT_AREA, room_ids, _passes(params))
                )
            else:
                coords = params.get("coordinates") or []
                if not isinstance(coords, list):
                    coords = str(coords).split(",")
                try:
                    values = [int(round(float(v))) for v in coords]
                except (TypeError, ValueError):
                    values = []
                if len(values) != 4:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="zone_four_values"
                    )
                self._plan([])
                await self._start_job(
                    area(CleanMode.CUSTOM_AREA, values, _passes(params))
                )
            return
        await self._device.execute_command(self._capability.custom.set(command, params))

    def _room_id(self, room: int | str) -> int:
        """Resolve a room given by number or by name (as shown on the map)."""
        if isinstance(room, int) or str(room).isdigit():
            return int(room)
        wanted = slugify(str(room))
        # The name shown on the map first: the Home Assistant area of the room.
        map_id = str(getattr(self._rooms, "map_id", None) or "") or None
        for room_id, name in area_names(self.hass, self.entity_id, map_id).items():
            if slugify(name) == wanted and room_id.lstrip("-").isdigit():
                return int(room_id)
        for r in self._rooms.rooms if self._rooms else []:
            if slugify(r.name) == wanted:
                return r.id
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_room",
            translation_placeholders={"room": str(room)},
        )

    def _area_capability(self) -> Any:
        area = self._capability.clean.action.area
        if area is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="area_not_supported"
            )
        return area

    async def async_clean_rooms(self, rooms: list[int | str], cleanings: int = 1) -> None:
        """Action yeedi.clean_rooms: clean rooms by number or name, in the given order."""
        area = self._area_capability()
        room_ids = [self._room_id(r) for r in rooms]
        self._plan(room_ids)
        await self._start_job(area(CleanMode.SPOT_AREA, room_ids, cleanings))

    async def async_clean_zone(self, zone: list[float], cleanings: int = 1) -> None:
        """Action yeedi.clean_zone: clean a rectangle given in metres [x1, y1, x2, y2]."""
        area = self._area_capability()
        x1, y1, x2, y2 = zone
        # The robot wants millimetres, min corner first. It cleans a zone in ~30 cm
        # strips and does a thin rectangle in one straight line: like the yeedi app,
        # widen each side to at least 1 m, around the rectangle given.
        min_x, max_x = _min_side(x1, x2, MIN_ZONE_SIDE_M)
        min_y, max_y = _min_side(y1, y2, MIN_ZONE_SIDE_M)
        coords = [int(round(v * 1000)) for v in (min_x, min_y, max_x, max_y)]
        self._plan([])
        await self._start_job(area(CleanMode.CUSTOM_AREA, coords, cleanings))

    def _last_seen_segments(self) -> list[Segment]:
        """The rooms as the user last mapped them to Home Assistant areas, if ever."""
        if self.registry_entry is None:
            return []
        return list(self.last_seen_segments or [])

    def _all_maps_listed(self) -> bool:
        """Does the robot list all its maps, or only the current one?

        The yeedi models that never answer getCachedMapInfo give their current map only
        (``GetMapInfoV2``): there, a map missing from the list may still exist.
        """
        map_caps = self._capability.map
        commands = map_caps.cached_info.get if map_caps else []
        return not any(isinstance(command, GetMapInfoV2) for command in commands)

    def _get_segments(self) -> list[Segment]:
        last_seen = self._last_seen_segments()
        if self._rooms is None:
            # Nothing reported yet: what the user mapped, so that nothing looks changed.
            return last_seen
        map_id = str(
            getattr(self._rooms, "map_id", None)
            or next((i for i, m in self._maps.items() if m.using), None)
            or next(iter(self._maps), "0")
        )
        map_name = self._maps[map_id].name if map_id in self._maps else None
        # The robot reports the rooms of its current map only. The rooms of its other
        # maps stay as the user last mapped them, as in the Ecovacs integration, unless
        # the robot lists its maps and that map is no longer among them.
        keep_all = not self._maps or not self._all_maps_listed()
        segments = [
            segment
            for segment in last_seen
            if (other := _map_of(segment.id)) != map_id
            and (keep_all or other in self._maps)
        ]
        segments.extend(
            Segment(
                id=f"{map_id}{_SEGMENTS_SEPARATOR}{room.id}",
                name=room.name,
                group=map_name,
            )
            for room in self._rooms.rooms
        )
        return segments

    @callback
    def _check_segments_changed(self) -> None:
        """Rooms added, removed or split in the yeedi app: ask to map them again.

        Home Assistant shows a repair that opens its dialog to map the rooms to areas.
        """
        if (
            self.registry_entry is None
            or self._rooms is None
            or VacuumEntityFeature.CLEAN_AREA not in self.supported_features
            or (last_seen := self.last_seen_segments) is None
        ):
            return
        if {s.id for s in self._get_segments()} != {s.id for s in last_seen}:
            self.async_create_segments_issue()

    async def async_get_segments(self) -> list[Segment]:
        """Return the rooms as cleanable segments."""
        return self._get_segments()

    async def async_clean_segments(self, segment_ids: list[str], **kwargs: Any) -> None:
        """Clean the given rooms, in the order given.

        The robot cleans rooms of its current map only: the rooms of another map are
        left out, as in the Ecovacs integration.
        """
        # segment id = "<map id>_<room id>"; the room id is a number.
        current = {i for i, m in self._maps.items() if m.using}
        room_ids = []
        other_maps: list[str] = []
        for cid in segment_ids:
            map_id, sep, room_id = str(cid).rpartition(_SEGMENTS_SEPARATOR)
            if not sep or not room_id.isdigit():
                continue
            if current and map_id not in current:
                name = next(
                    (s.name for s in self._last_seen_segments() if s.id == cid), room_id
                )
                map_name = self._maps[map_id].name if map_id in self._maps else map_id
                _LOGGER.warning(
                    'Room "%s" is on the map "%s", not on the current map of the'
                    " robot: left out",
                    name,
                    map_name,
                )
                other_maps.append(map_name)
                continue
            room_ids.append(int(room_id))
        if not room_ids:
            if other_maps:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="rooms_on_other_map",
                    translation_placeholders={"map": other_maps[0]},
                )
            _LOGGER.warning("No valid room to clean in %s", segment_ids)
            return
        if TYPE_CHECKING:
            assert self._capability.clean.action.area is not None
        self._plan(room_ids)
        await self._start_job(
            self._capability.clean.action.area(CleanMode.SPOT_AREA, room_ids, 1)
        )
