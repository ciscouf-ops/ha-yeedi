"""A room or zone cleaning is a new job, even while the robot is paused (issue #9)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from deebot_client.capabilities import DeviceType
from deebot_client.command import Command
from deebot_client.events import RoomsEvent, StateEvent
from deebot_client.message import HandlingState
from deebot_client.models import CleanAction, CleanMode, DeviceInfo, Room, State

from custom_components.yeedi import vacuum as vacuum_module
from custom_components.yeedi.commands import (
    CleanAreaOrCleanAreaV2,
    CleanJobEvent,
    CleanV2OrClean,
    GetCleanInfoJob,
    GetCleanInfoV2Job,
    PlanSpotAreaV2,
    clean_job,
)
from custom_components.yeedi.device import YeediDevice
from custom_components.yeedi.hardware import yeedi_950_capabilities
from custom_components.yeedi.map_data import YeediMapData
from custom_components.yeedi.suction import YeediSuction
from custom_components.yeedi.vacuum import YeediVacuum

from .conftest import FakeDevice, FakeEventBus


def _response(code: int, msg: str) -> dict:
    return {"ret": "ok", "resp": {"header": {}, "body": {"code": code, "msg": msg}}}


NOT_SUPPORTED = _response(20003, "rcp not support")
UNKNOW_TYPE = _response(20003, "unknow type")  # the vac 2 pro's words
OK = _response(0, "ok")


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, dict]]:
    """What reaches the robot: (command name, arguments)."""
    calls: list[tuple[str, dict]] = []

    async def fake_request(self, authenticator, device_info):
        calls.append((self.NAME, self._args))
        return OK

    monkeypatch.setattr(Command, "_execute_api_request", fake_request)
    return calls


def _paused_bus() -> FakeEventBus:
    bus = FakeEventBus()
    bus.last[StateEvent] = StateEvent(State.PAUSED)
    return bus


async def test_rooms_while_paused_are_sent_as_a_start(sent) -> None:
    """deebot-client would send "resume" and drop the rooms: the robot kept its job."""
    await PlanSpotAreaV2(CleanMode.SPOT_AREA, [6], 1).execute(None, {"class": "aaxesz"}, _paused_bus())
    name, args = sent[-1]
    assert name == "clean_V2"
    assert args["act"] == "start"
    assert args["content"]["type"] == "spotArea"
    assert args["content"]["value"] == "6"
    await CleanAreaOrCleanAreaV2(CleanMode.CUSTOM_AREA, [0, 0, 1000, 1000], 1).execute(
        None, {"class": "04z443"}, _paused_bus()
    )
    assert sent[-1] == ("clean", {"act": "start", "type": "customArea", "content": "0,0,1000,1000", "count": 1})


async def test_fallbacks_are_new_jobs_too(sent) -> None:
    area = PlanSpotAreaV2(CleanMode.SPOT_AREA, [6, 7], 1)
    (fallback,) = area._handle_response(FakeEventBus(), UNKNOW_TYPE).requested_commands
    await fallback.execute(None, {"class": "aaxesz"}, _paused_bus())
    assert sent[-1][1]["act"] == "start"
    (last,) = fallback._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    await last.execute(None, {"class": "aaxesz"}, _paused_bus())
    assert sent[-1] == ("clean", {"act": "start", "type": "spotArea", "content": "6,7", "count": 1})


async def test_plain_start_while_paused_still_resumes(sent) -> None:
    await CleanV2OrClean(CleanAction.START).execute(None, {"class": "aaxesz"}, _paused_bus())
    assert sent[-1][1]["act"] == "resume"


def test_stop_refused_is_retried_with_the_action_alone() -> None:
    stop = CleanV2OrClean(CleanAction.STOP)
    assert stop._args == {"act": "stop", "content": {"type": ""}}
    (bare,) = stop._handle_response(FakeEventBus(), UNKNOW_TYPE).requested_commands
    assert (bare.NAME, bare._args) == ("clean_V2", {"act": "stop"})
    (last,) = bare._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert (last.NAME, last._args) == ("clean", {"act": "stop"})
    # A start refused still goes straight to clean.
    (start,) = CleanV2OrClean(CleanAction.START)._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert start.NAME == "clean"


def test_clean_job_from_the_clean_info() -> None:
    assert clean_job({"trigger": "none", "state": "idle"}) == CleanJobEvent(active=False)
    assert clean_job({"code": 0}) is None
    old = clean_job({"state": "clean", "cleanState": {"type": "spotArea", "content": "2,3", "motionState": "pause"}})
    assert (old.active, old.kind, old.rooms, old.motion) == (True, "spotArea", (2, 3), "pause")
    v2 = clean_job({"state": "clean", "cleanState": {"motionState": "working", "content": {"type": "spotArea", "value": "6"}}})
    assert (v2.kind, v2.rooms) == ("spotArea", (6,))
    free = clean_job({"state": "clean", "cleanState": {"content": {"type": "freeClean", "value": "1,6;2,7"}}})
    assert free.rooms == (6, 7)
    zone = clean_job({"state": "clean", "cleanState": {"type": "customArea", "content": "-1051,3204,101,4501"}})
    assert zone.zones == ((-1051.0, 3204.0, 101.0, 4501.0),)
    auto = clean_job({"state": "washing", "cleanState": {"content": {"subContent": {"type": "auto"}}}})
    assert (auto.active, auto.kind, auto.rooms) == (True, "auto", ())
    assert clean_job({"state": "clean", "cleanState": "garbage"}).active


def test_clean_info_tells_state_and_job() -> None:
    bus = FakeEventBus()
    data = {"trigger": "app", "state": "clean", "cleanState": {"type": "spotArea", "content": "1,4", "motionState": "working"}}
    result = GetCleanInfoJob._handle_body_data_dict(bus, data)
    assert result.state == HandlingState.SUCCESS
    assert StateEvent(State.CLEANING) in bus.notified
    assert bus.last[CleanJobEvent].rooms == (1, 4)
    # A robot that does not know getCleanInfo gets getCleanInfo_V2, and no ping-pong.
    (v2,) = GetCleanInfoJob()._handle_response(bus, NOT_SUPPORTED).requested_commands
    assert v2.NAME == "getCleanInfo_V2"
    assert v2._handle_response(bus, NOT_SUPPORTED).state == HandlingState.FAILED
    assert GetCleanInfoV2Job()._fallback().NAME == "getCleanInfo"


async def test_device_reads_the_job_it_pushes() -> None:
    api = {"did": "d1", "class": "aaxesz", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    device = YeediDevice(DeviceInfo(api, yeedi_950_capabilities(clean_v2_first=True)), MagicMock())
    payload = b'{"header":{},"body":{"data":{"trigger":"app","state":"clean","cleanState":{"router":"plan","content":{"type":"spotArea","value":"3,5"},"motionState":"working"}}}}'
    device._handle_message("onCleanInfo_V2", payload)
    assert device.events.get_last_event(StateEvent) == StateEvent(State.CLEANING)
    assert device.events.get_last_event(CleanJobEvent).rooms == (3, 5)
    device._handle_message("onCleanInfo", '{"body":{"data":{"state":"idle"}}}')
    assert not device.events.get_last_event(CleanJobEvent).active
    device._handle_message("onCleanInfo", b"not json")  # ignored, nothing raised
    await device.events.teardown()


class _Robot(FakeDevice):
    """A robot that reports idle once it is told to stop."""

    async def execute_command(self, command) -> None:
        self.commands.append(command)
        if command == ("clean", CleanAction.STOP):
            self.events.last[StateEvent] = StateEvent(State.IDLE)


def _vacuum():
    caps = MagicMock()
    caps.device_type = DeviceType.VACUUM
    caps.fan_speed = None
    caps.water = None
    caps.clean.action.command = lambda action: ("clean", action)
    caps.clean.action.area = lambda mode, value, cleanings: ("area", mode, ",".join(str(i) for i in value), cleanings)
    device = _Robot(capabilities=caps)
    vac = YeediVacuum(device, YeediSuction(device))
    vac.hass = MagicMock()
    vac.async_write_ha_state = lambda: None
    return device, vac


async def test_rooms_without_a_job_start_right_away() -> None:
    device, vac = _vacuum()
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    await vac.async_clean_rooms([2])
    assert device.commands == [("area", CleanMode.SPOT_AREA, "2", 1)]


@pytest.mark.parametrize("state", [State.PAUSED, State.CLEANING, State.RETURNING])
async def test_job_is_stopped_before_new_rooms(state) -> None:
    device, vac = _vacuum()
    device.events.last[StateEvent] = StateEvent(state)
    await vac.async_clean_segments(["m1_4"])
    assert device.commands == [("clean", CleanAction.STOP), ("area", CleanMode.SPOT_AREA, "4", 1)]


async def test_paused_job_on_the_dock_is_stopped_too(monkeypatch) -> None:
    """Back on its dock the robot may say docked while it keeps its paused job."""
    monkeypatch.setattr(vacuum_module, "_STOP_WAIT_S", 0.05)
    device, vac = _vacuum()
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    vac._job = CleanJobEvent(active=True, kind="spotArea", motion="pause", rooms=(1, 2))
    await vac.async_send_command("spot_area", {"rooms": "3"})
    assert device.commands == [("clean", CleanAction.STOP), ("area", CleanMode.SPOT_AREA, "3", 1)]
    # A robot that never says it stopped still gets the new job, after a short wait.
    assert StateEvent in device.events.refreshed


async def test_start_while_paused_is_still_a_resume() -> None:
    device, vac = _vacuum()
    vac._attr_activity = vacuum_module.VacuumActivity.PAUSED
    await vac.async_start()
    assert device.commands == [("clean", CleanAction.RESUME)]


async def test_map_follows_the_job_the_robot_reports(hass, device) -> None:
    data = YeediMapData(hass, device)
    await data.async_start()
    await device.events.emit(RoomsEvent("m1", [Room("A", 1, "0,0;1000,0;1000,1000;0,1000"), Room("B", 2, "")]))
    data.set_plan([1])  # what Home Assistant asked for
    await device.events.emit(CleanJobEvent(active=True, kind="spotArea", motion="working", rooms=(2, 1)))
    assert data.as_dict()["job"] == {"kind": "spotArea", "rooms": [2, 1], "zones": [], "paused": False, "paused_since": None}
    assert data._plan == [2, 1]  # what the robot really does
    await device.events.emit(CleanJobEvent(active=True, kind="customArea", motion="pause", zones=((0.0, 0.0, 500.0, 500.0),)))
    assert data.as_dict()["job"]["zones"] == [[0.0, 0.0, 500.0, 500.0]]
    assert data.as_dict()["job"]["paused"] is True
    since = data.as_dict()["job"]["paused_since"]
    assert since is not None and data._to_save()["job_paused_at"] == since
    assert data._plan == []
    await device.events.emit(CleanJobEvent(active=False))
    assert data.as_dict()["job"] is None
    data.stop()


async def test_finished_job_still_reported_on_the_dock_is_stopped(monkeypatch) -> None:
    """Issue #9: back on its dock after a room, the robot still reports that job."""
    monkeypatch.setattr(vacuum_module, "_STOP_WAIT_S", 0.05)
    device, vac = _vacuum()
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    vac._job = CleanJobEvent(active=True, kind="spotArea", motion="working", rooms=(1,))
    await vac.async_clean_rooms([2])
    assert device.commands == [("clean", CleanAction.STOP), ("area", CleanMode.SPOT_AREA, "2", 1)]


async def test_robot_that_keeps_its_last_job_is_always_stopped_first(monkeypatch) -> None:
    """Issue #9: docked, no job reported, and the vac 2 pro still redoes its last room."""
    from custom_components.yeedi.commands import PlanSpotAreaV2

    monkeypatch.setattr(vacuum_module, "_STOP_SETTLE_S", 0)
    device, vac = _vacuum()
    device.capabilities.clean.action.area = PlanSpotAreaV2
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    vac._job = CleanJobEvent(active=False)
    await vac.async_clean_rooms([7])
    assert device.commands[0] == ("clean", CleanAction.STOP)
    assert isinstance(device.commands[1], PlanSpotAreaV2) and len(device.commands) == 2


async def test_no_job_reported_starts_right_away() -> None:
    device, vac = _vacuum()
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    vac._job = CleanJobEvent(active=False)
    await vac.async_clean_rooms([2])
    assert device.commands == [("area", CleanMode.SPOT_AREA, "2", 1)]


async def test_resume_as_sent_while_docked(sent) -> None:
    """A job paused on the dock: resume stays resume (deebot-client would start anew)."""
    from custom_components.yeedi.commands import as_sent

    bus = FakeEventBus()
    bus.last[StateEvent] = StateEvent(State.DOCKED)
    await as_sent(CleanV2OrClean(CleanAction.RESUME)).execute(None, {"class": "aaxesz"}, bus)
    assert sent[-1] == ("clean_V2", {"act": "resume", "content": {}})
    # Without it, deebot-client turns it into a new start.
    await CleanV2OrClean(CleanAction.RESUME).execute(None, {"class": "aaxesz"}, bus)
    assert sent[-1][1]["act"] == "start"
    # The fallbacks keep the action too.
    command = as_sent(CleanV2OrClean(CleanAction.RESUME))
    (bare,) = command._handle_response(bus, UNKNOW_TYPE).requested_commands
    await bare.execute(None, {"class": "aaxesz"}, bus)
    assert sent[-1] == ("clean_V2", {"act": "resume"})


async def test_start_resumes_a_job_paused_on_the_dock(sent) -> None:
    caps = MagicMock()
    caps.device_type = DeviceType.VACUUM
    caps.fan_speed = None
    caps.water = None
    caps.clean.action.command = CleanV2OrClean
    device = FakeDevice(capabilities=caps)
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    vac = YeediVacuum(device, YeediSuction(device))
    vac.hass = MagicMock()
    vac.async_write_ha_state = lambda: None
    vac._attr_activity = vacuum_module.VacuumActivity.DOCKED
    vac._job = CleanJobEvent(active=True, kind="spotArea", motion="pause", rooms=(1, 2))
    await vac.async_start()
    (command,) = device.commands
    await command.execute(None, {"class": "aaxesz"}, device.events)
    assert sent[-1][1]["act"] == "resume"
    # No paused job: a plain start, which cleans everything.
    vac._job = CleanJobEvent(active=False)
    await vac.async_start()
    await device.commands[-1].execute(None, {"class": "aaxesz"}, device.events)
    assert sent[-1][1] == {"act": "start", "content": {"type": "auto"}}


async def test_start_after_a_long_pause_on_the_dock_is_a_new_cleaning(sent) -> None:
    """Paused on the dock for more than 6 hours: the old job is stopped, then a start."""
    import time
    from types import SimpleNamespace

    caps = MagicMock()
    caps.device_type = DeviceType.VACUUM
    caps.fan_speed = None
    caps.water = None
    caps.clean.action.command = lambda action: SimpleNamespace(action=action)
    device = FakeDevice(capabilities=caps)
    device.events.last[StateEvent] = StateEvent(State.DOCKED)
    map_data = MagicMock()
    vac = YeediVacuum(device, YeediSuction(device), map_data)
    vac.hass = MagicMock()
    vac.async_write_ha_state = lambda: None
    vac._attr_activity = vacuum_module.VacuumActivity.DOCKED
    vac._job = CleanJobEvent(active=True, kind="spotArea", motion="pause", rooms=(1, 2))

    async def execute(command) -> None:
        device.commands.append(command)
        if command.action is CleanAction.STOP:
            vac._job = CleanJobEvent(active=False)  # the robot drops its job

    device.execute_command = execute
    map_data.job_paused_since = time.time() - 7 * 3600
    await vac.async_start()
    assert [c.action for c in device.commands] == [CleanAction.STOP, CleanAction.START]
    map_data.set_plan.assert_called_with(None)
    # Paused an hour ago: carried on, as before.
    device.commands.clear()
    vac._job = CleanJobEvent(active=True, kind="spotArea", motion="pause", rooms=(1, 2))
    map_data.job_paused_since = time.time() - 3600
    await vac.async_start()
    assert [c.action for c in device.commands] == [CleanAction.RESUME]
    # Since when is not known (no map data): carried on too.
    device.commands.clear()
    map_data.job_paused_since = None
    await vac.async_start()
    assert [c.action for c in device.commands] == [CleanAction.RESUME]
    # The card's "Resume" (send_command resume) carries on whatever the age of the pause.
    device.commands.clear()
    map_data.job_paused_since = time.time() - 30 * 3600
    await vac.async_send_command("resume")
    assert [c.action for c in device.commands] == [CleanAction.RESUME]
