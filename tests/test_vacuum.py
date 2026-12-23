"""Tests for the vacuum entity: rooms as segments, room cleaning commands."""

from __future__ import annotations

from unittest.mock import MagicMock

from deebot_client.capabilities import DeviceType
from deebot_client.events import RoomsEvent
from deebot_client.events.map import Map
from deebot_client.models import CleanMode, Room
from deebot_client.rs.map import RotationAngle
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.yeedi.suction import YeediSuction
from custom_components.yeedi.vacuum import YeediVacuum

from .conftest import FakeDevice


def _vacuum():
    caps = MagicMock()
    caps.device_type = DeviceType.VACUUM
    caps.fan_speed = None
    caps.water = None
    caps.clean.action.area = lambda mode, value, cleanings: ("area", mode, ",".join(str(i) for i in value), cleanings)
    caps.custom.set = lambda name, args: ("custom", name, args)
    device = FakeDevice(capabilities=caps)
    vac = YeediVacuum(device, YeediSuction(device))
    vac.hass = MagicMock()
    vac.async_write_ha_state = lambda: None
    return device, vac


async def test_segments_and_rooms_attribute() -> None:
    device, vac = _vacuum()
    vac._rooms = RoomsEvent("m1", [Room("Living Room", 2, ""), Room("Default", 1, ""), Room("Default", 5, "")])
    segments = await vac.async_get_segments()
    assert [(s.id, s.name) for s in segments] == [("m1_2", "Living Room"), ("m1_1", "Default"), ("m1_5", "Default")]
    assert vac.extra_state_attributes["rooms"] == {"living_room": 2, "default": [1, 5]}


async def test_clean_segments_keeps_order() -> None:
    device, vac = _vacuum()
    await vac.async_clean_segments(["m1_3", "m1_1", "m1_2"])
    assert device.commands[-1] == ("area", CleanMode.SPOT_AREA, "3,1,2", 1)
    await vac.async_clean_segments(["bad"])  # nothing valid: no command sent
    assert len(device.commands) == 1


def _map(map_id: str, name: str, using: bool) -> Map:
    return Map(id=map_id, name=name, using=using, built=True, angle=RotationAngle.from_int(0))


def _mapped(vac, *segments: tuple[str, str]) -> None:
    """The rooms as the user mapped them to areas (kept by Home Assistant)."""
    seen = [{"id": i, "name": n, "group": None} for i, n in segments]
    vac.registry_entry = MagicMock(options={"vacuum": {"last_seen_segments": seen}})


async def test_rooms_of_the_other_maps_stay_mapped() -> None:
    """The robot reports the rooms of its current map only, as in the Ecovacs integration."""
    device, vac = _vacuum()
    _mapped(vac, ("m1_1", "Kitchen"), ("m2_1", "Bedroom"), ("m3_1", "Attic"))
    vac._maps = {"m1": _map("m1", "Ground", True), "m2": _map("m2", "Upstairs", False)}
    vac._rooms = RoomsEvent("m1", [Room("Kitchen", 1, ""), Room("Hall", 2, "")])
    segments = await vac.async_get_segments()
    # Map m3 is no longer among the robot's maps: its room goes.
    assert [(s.id, s.group) for s in segments] == [("m2_1", None), ("m1_1", "Ground"), ("m1_2", "Ground")]


async def test_rooms_of_the_other_maps_stay_when_the_robot_lists_only_its_map() -> None:
    """The yeedi models that answer getMapInfo_V2 give their current map only."""
    from custom_components.yeedi.commands import GetMapInfoV2

    device, vac = _vacuum()
    device.capabilities.map.cached_info.get = [GetMapInfoV2()]
    _mapped(vac, ("m1_1", "Kitchen"), ("m2_1", "Bedroom"))
    vac._maps = {"m1": _map("m1", "standard", True)}
    vac._rooms = RoomsEvent("m1", [Room("Kitchen", 1, "")])
    assert [s.id for s in await vac.async_get_segments()] == ["m2_1", "m1_1"]


async def test_changed_rooms_raise_the_repair_of_home_assistant() -> None:
    device, vac = _vacuum()
    vac.async_create_segments_issue = MagicMock()
    vac._maps = {"m1": _map("m1", "Ground", True)}
    # Never mapped: nothing to compare with.
    vac.registry_entry = MagicMock(options={})
    vac._rooms = RoomsEvent("m1", [Room("Kitchen", 1, "")])
    vac._check_segments_changed()
    vac.async_create_segments_issue.assert_not_called()
    # Mapped, then the room is split in the yeedi app.
    _mapped(vac, ("m1_1", "Kitchen"))
    vac._check_segments_changed()
    vac.async_create_segments_issue.assert_not_called()
    vac._rooms = RoomsEvent("m1", [Room("Kitchen", 1, ""), Room("Pantry", 2, "")])
    vac._check_segments_changed()
    vac.async_create_segments_issue.assert_called_once()


async def test_the_rooms_of_another_map_are_left_out() -> None:
    device, vac = _vacuum()
    _mapped(vac, ("m1_1", "Kitchen"), ("m2_1", "Bedroom"))
    vac._maps = {"m1": _map("m1", "Ground", True), "m2": _map("m2", "Upstairs", False)}
    vac._rooms = RoomsEvent("m1", [Room("Kitchen", 1, "")])
    await vac.async_clean_segments(["m2_1", "m1_1"])
    assert device.commands == [("area", CleanMode.SPOT_AREA, "1", 1)]
    with pytest.raises(ServiceValidationError) as err:
        await vac.async_clean_segments(["m2_1"])
    assert err.value.translation_key == "rooms_on_other_map"
    assert err.value.translation_placeholders == {"map": "Upstairs"}
    assert len(device.commands) == 1


async def test_send_command_spot_and_custom_area() -> None:
    device, vac = _vacuum()
    await vac.async_send_command("spot_area", {"rooms": [2, 1], "cleanings": 2})
    assert device.commands[-1] == ("area", CleanMode.SPOT_AREA, "2,1", 2)
    # A coordinates string must reach the robot as four numbers, not as characters.
    await vac.async_send_command("custom_area", {"coordinates": "-350,1050,3000,6000"})
    assert device.commands[-1] == ("area", CleanMode.CUSTOM_AREA, "-350,1050,3000,6000", 1)
    await vac.async_send_command("custom_area", {"coordinates": [0, 0, 1000.4, 1000]})
    assert device.commands[-1] == ("area", CleanMode.CUSTOM_AREA, "0,0,1000,1000", 1)
    with pytest.raises(ServiceValidationError):
        await vac.async_send_command("custom_area", {"coordinates": "0,0,1000"})
    await vac.async_send_command("spot_area", {"rooms": "12,3"})
    assert device.commands[-1] == ("area", CleanMode.SPOT_AREA, "12,3", 1)
    await vac.async_send_command("setMopMute", {"enable": 1})
    assert device.commands[-1] == ("custom", "setMopMute", {"enable": 1})
    with pytest.raises(ServiceValidationError):
        await vac.async_send_command("spot_area", {})
    with pytest.raises(ServiceValidationError):
        await vac.async_send_command("spot_area", [1, 2])


async def test_clean_rooms_by_name_and_number() -> None:
    device, vac = _vacuum()
    vac._rooms = RoomsEvent("m1", [Room("Cuisine", 2, ""), Room("Salon", 4, "")])
    await vac.async_clean_rooms(["Cuisine", 4, "salon"], cleanings=2)
    assert device.commands == [("area", CleanMode.SPOT_AREA, "2,4,4", 2)]


async def test_clean_rooms_unknown_name() -> None:
    device, vac = _vacuum()
    vac._rooms = RoomsEvent("m1", [Room("Cuisine", 2, "")])
    with pytest.raises(ServiceValidationError):
        await vac.async_clean_rooms(["Garage"])
    assert device.commands == []


async def test_clean_zone_metres_to_millimetres_sorted() -> None:
    device, vac = _vacuum()
    await vac.async_clean_zone([1.0, 2.4, -1.5, 0.2])
    assert device.commands == [("area", CleanMode.CUSTOM_AREA, "-1500,200,1000,2400", 1)]


async def test_clean_zone_thin_rectangle_widened_to_one_metre() -> None:
    device, vac = _vacuum()
    # 20 cm wide, 3 m long: widened to 1 m around its middle (x = 0.1).
    await vac.async_clean_zone([0.0, 0.0, 0.2, 3.0])
    assert device.commands == [("area", CleanMode.CUSTOM_AREA, "-400,0,600,3000", 1)]


async def test_cleaning_plans_reach_the_map() -> None:
    from unittest.mock import MagicMock as _M

    device, vac = _vacuum()
    vac._map_data = _M()
    await vac.async_clean_segments(["m1_3", "m1_1"])
    vac._map_data.set_plan.assert_called_with([3, 1])
    await vac.async_clean_rooms([2])
    vac._map_data.set_plan.assert_called_with([2])
    await vac.async_clean_zone([0.0, 0.0, 2.0, 2.0])
    vac._map_data.set_plan.assert_called_with([])
    await vac.async_send_command("spot_area", {"rooms": "4,0"})
    vac._map_data.set_plan.assert_called_with([4, 0])
    await vac.async_start()
    vac._map_data.set_plan.assert_called_with(None)


async def test_alert_while_docked_is_not_an_error() -> None:
    """A robot charging on its dock reports an "alert" with no error code: still docked."""
    from unittest.mock import AsyncMock

    from deebot_client.events import ErrorEvent, StateEvent
    from deebot_client.models import State
    from homeassistant.components.vacuum import VacuumActivity

    device, vac = _vacuum()
    vac.async_get_last_state = AsyncMock(return_value=None)
    vac._capability.map = None
    await vac.async_added_to_hass()
    state_event = vac._capability.state.event
    error_event = vac._capability.error.event

    async def emit(event_type, event) -> None:
        for handler in list(device.events.handlers[event_type]):
            await handler(event)

    # At start-up the robot's last state (an alert) comes first: the robot is asked again.
    await emit(state_event, StateEvent(State.ERROR))
    assert vac.activity == VacuumActivity.ERROR
    assert device.events.refreshed == [state_event]
    # Its answer: charging on the dock, then the same alert.
    await emit(state_event, StateEvent(State.DOCKED))
    await emit(state_event, StateEvent(State.ERROR))
    assert vac.activity == VacuumActivity.DOCKED
    assert device.events.refreshed == [state_event]  # asked once only
    # A real error (code != 0) on the dock still shows.
    await emit(error_event, ErrorEvent(102, "HostHang"))
    assert vac.activity == VacuumActivity.ERROR
    # Off the dock, an error state shows as before.
    await emit(state_event, StateEvent(State.CLEANING))
    await emit(error_event, ErrorEvent(0, "NoError"))
    await emit(state_event, StateEvent(State.ERROR))
    assert vac.activity == VacuumActivity.ERROR


async def test_start_refused_by_the_robot_is_kept() -> None:
    """An error right after a start (no dustbin) is the robot's refusal: kept, and an event."""
    from unittest.mock import AsyncMock

    from deebot_client.events import ErrorEvent, StateEvent
    from deebot_client.models import State
    from homeassistant.components.vacuum import VacuumActivity

    device, vac = _vacuum()
    vac.async_get_last_state = AsyncMock(return_value=None)
    vac._capability.map = None
    vac.entity_id = "vacuum.robot"
    await vac.async_added_to_hass()
    error_event = vac._capability.error.event

    async def emit(event_type, event) -> None:
        for handler in list(device.events.handlers[event_type]):
            await handler(event)

    # What recent robots report through the same event without it being a problem
    # ("position updated") is neither an error nor a refusal, even right after a start.
    await vac.async_start()
    await emit(error_event, ErrorEvent(1071, "Position updated"))
    assert vac.extra_state_attributes["start_refused"] is None
    assert vac.extra_state_attributes["error"] is None
    assert vac.activity != VacuumActivity.ERROR
    vac.hass.bus.async_fire.assert_not_called()
    vac._start_asked = None

    # An error with no start before it is only an error.
    await emit(error_event, ErrorEvent(110, "NoDustBox"))
    assert vac.extra_state_attributes["start_refused"] is None
    vac.hass.bus.async_fire.assert_not_called()
    await emit(error_event, ErrorEvent(0, "NoError"))

    await vac.async_start()
    await emit(error_event, ErrorEvent(110, "NoDustBox"))
    refused = vac.extra_state_attributes["start_refused"]
    assert (refused["problem"], refused["code"]) == ("no_dustbin", 110)
    name, data = vac.hass.bus.async_fire.call_args.args
    assert name == "yeedi_start_refused"
    assert (data["entity_id"], data["problem"]) == ("vacuum.robot", "no_dustbin")
    # The error goes away within a second: the reason stays...
    await emit(error_event, ErrorEvent(0, "NoError"))
    assert vac.extra_state_attributes["start_refused"]["problem"] == "no_dustbin"
    # ...until the next start is sent, or the robot starts.
    await vac.async_start()
    assert vac.extra_state_attributes["start_refused"] is None
    await emit(error_event, ErrorEvent(110, "NoDustBox"))
    assert vac.extra_state_attributes["start_refused"] is not None
    await emit(vac._capability.state.event, StateEvent(State.CLEANING))
    assert vac.extra_state_attributes["start_refused"] is None


async def test_start_accepted_then_ignored_is_sent_the_other_way(monkeypatch) -> None:
    """A robot that answers "ok" and stays on its dock gets the start the other way, once."""
    import asyncio
    from unittest.mock import AsyncMock

    from deebot_client.events import ErrorEvent, StateEvent
    from deebot_client.models import State
    from homeassistant.components.vacuum import VacuumActivity

    from custom_components.yeedi import vacuum as vacuum_module

    monkeypatch.setattr(vacuum_module, "_IGNORED_AFTER_S", 0.02)
    monkeypatch.setattr(vacuum_module, "_IGNORED_GRACE_S", 0.02)

    class Start:
        NAME = "clean"

        def _fallback(self):
            return other

    class Other:
        NAME = "clean_V2"

    start, other = Start(), Other()

    async def setup():
        device, vac = _vacuum()
        vac.async_get_last_state = AsyncMock(return_value=None)
        vac._capability.map = None
        vac._capability.clean.action.command = lambda action: start
        vac.entity_id = "vacuum.robot"

        async def execute(command):
            device.commands.append(command)
            return {"ret": "ok"}

        device.execute_command = execute
        await vac.async_added_to_hass()
        state_event = vac._capability.state.event

        async def emit(event_type, event) -> None:
            for handler in list(device.events.handlers[event_type]):
                await handler(event)

        await emit(state_event, StateEvent(State.DOCKED))
        return device, vac, lambda event: emit(type(event) if not isinstance(event, StateEvent) else state_event, event)

    # Ignored: asked where it stands, then the other way; it starts, and that is kept.
    device, vac, emit = await setup()
    await vac.async_start()
    await asyncio.sleep(0.03)
    assert device.commands == [start] and device.events.refreshed  # asked first
    await asyncio.sleep(0.03)
    assert device.commands == [start, other]
    await emit(StateEvent(State.CLEANING))
    await asyncio.sleep(0.04)
    assert vac._other_way
    await emit(StateEvent(State.DOCKED))
    await vac.async_start()
    assert device.commands[-1] is other  # the other way first from now on
    await asyncio.sleep(0.08)
    assert device.commands == [start, other, other]  # and nothing to try after it

    # It starts: nothing more is sent.
    device, vac, emit = await setup()
    await vac.async_start()
    await emit(StateEvent(State.CLEANING))
    await asyncio.sleep(0.08)
    assert device.commands == [start] and not vac._other_way

    # It refuses (no dustbin): not ignored, nothing more is sent.
    device, vac, emit = await setup()
    await vac.async_start()
    error_event = vac._capability.error.event
    for handler in list(device.events.handlers[error_event]):
        await handler(ErrorEvent(110, "NoDustBox"))
    for handler in list(device.events.handlers[error_event]):
        await handler(ErrorEvent(0, "NoError"))
    await emit(StateEvent(State.DOCKED))
    await asyncio.sleep(0.08)
    assert device.commands == [start]
    assert vac.activity == VacuumActivity.DOCKED

    # Stopped by the user in the meantime: the check is dropped.
    device, vac, emit = await setup()
    await vac.async_start()
    await vac.async_return_to_base()
    await asyncio.sleep(0.08)
    assert other not in device.commands

    # The robot answered that it does not know the command: its fallback has just been
    # sent by the command itself, nothing more to try.
    device, vac, emit = await setup()

    async def unknown(command):
        device.commands.append(command)
        return {"ret": "ok", "resp": {"body": {"code": 20003, "msg": "rcp not support"}}}

    device.execute_command = unknown
    await vac.async_start()
    await asyncio.sleep(0.08)
    assert device.commands == [start]

    # The robot did not get the command (out of reach): nothing to send again.
    device, vac, emit = await setup()

    async def lost(command):
        device.commands.append(command)
        return {}

    device.execute_command = lost
    await vac.async_start()
    await asyncio.sleep(0.08)
    assert device.commands == [start]


def test_send_command_passes_are_one_or_two() -> None:
    """``vacuum.send_command`` takes free values: the passes stay 1 or 2, as the actions."""
    from custom_components.yeedi.vacuum import _passes

    assert _passes({}) == 1
    assert _passes({"cleanings": "2"}) == 2
    assert _passes({"cleanings": 5}) == 2
    assert _passes({"cleanings": 0}) == 1
    assert _passes({"cleanings": "twice"}) == 1
    assert _passes({"cleanings": None}) == 1
