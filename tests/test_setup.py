"""The whole integration, set up for each model as Home Assistant does it.

Nothing leaves the test (no cloud, no MQTT): the commands the robots would get are
recorded instead. Each model is set up with its real sheet: every platform must load
without an error, the actions must reach the robot and the entry must unload cleanly.
"""

from __future__ import annotations

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

from deebot_client.api_client import Devices
from deebot_client.command import DeviceCommandResult
from deebot_client.events import RoomsEvent, StateEvent
from deebot_client.hardware import get_static_device_info
from deebot_client.models import DeviceInfo, Room, State
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_COUNTRY, CONF_DEVICE_ID, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yeedi.commands import CleanJobEvent
from custom_components.yeedi.const import DOMAIN
from custom_components.yeedi.controller import YeediController
from custom_components.yeedi.device import YeediDevice
from custom_components.yeedi.hardware import YEEDI_MODELS, register_yeedi_models

from .test_room_rebuild import BATH, KITCHEN, LOUNGE, _cut, _dense

ACCOUNT = {
    CONF_USERNAME: "me@example.com",
    CONF_PASSWORD: "secret",
    CONF_COUNTRY: "FR",
    CONF_DEVICE_ID: "ABCD1234",
}
UNKNOWN = "zz9zz9"  # a model nobody has reported yet: experimental mode


def _text(points: list[list[float]]) -> str:
    return ";".join(f"{x:.0f},{y:.0f}" for x, y in points)


async def _settle(hass: HomeAssistant) -> None:
    """Let deebot-client's own tasks (event handlers, refreshes) run."""
    for _ in range(3):
        await asyncio.sleep(0)
        await hass.async_block_till_done()


@pytest.mark.parametrize("model", [*YEEDI_MODELS, UNKNOWN])
async def test_whole_integration(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, model: str
) -> None:
    caplog.set_level(logging.WARNING)
    # The card needs the real frontend, which the tests do not have.
    hass.config.components.update({"frontend", "http", "websocket_api"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    register_yeedi_models()
    api = {"did": "d1", "class": model, "resource": "r", "name": "SN1", "nick": "Robbie", "company": "eco-ng"}
    static = await get_static_device_info(model)
    assert (static is None) is (model == UNKNOWN)
    devices = Devices([DeviceInfo(api, static)], [], []) if static else Devices([], [], [api])
    sent: list = []

    async def execute(self: YeediDevice, command):  # noqa: ANN202
        sent.append(command)
        await asyncio.sleep(0)  # the robot answers later, as over the network
        return DeviceCommandResult(device_reached=True)

    def names() -> list[str]:
        return [command.NAME for command in sent]

    entry = MockConfigEntry(domain=DOMAIN, data=ACCOUNT)
    entry.add_to_hass(hass)
    with (
        patch("custom_components.yeedi.add_extra_js_url"),
        patch(
            "custom_components.yeedi.controller.ApiClient.get_devices",
            AsyncMock(return_value=devices),
        ),
        patch.object(
            YeediController,
            "_get_mqtt_client",
            AsyncMock(return_value=MagicMock(disconnect=AsyncMock())),
        ),
        patch.object(YeediDevice, "initialize", AsyncMock()),
        patch.object(YeediDevice, "_execute_command", execute),
        patch("custom_components.yeedi.vacuum._STOP_WAIT_S", 0.05),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await _settle(hass)
        assert entry.state is ConfigEntryState.LOADED
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert {"vacuum", "event", "sensor", "button"} <= {e.domain for e in entities}
        for entity in entities:
            if not entity.disabled:
                assert hass.states.get(entity.entity_id) is not None, entity.entity_id
        assert "getMajorMap" not in names()  # nothing asked of the map image at start

        (device,) = entry.runtime_data.devices
        events = device.events
        vacuum = next(e.entity_id for e in entities if e.domain == "vacuum")

        events.notify(StateEvent(State.DOCKED))
        rooms = [Room("Kitchen", 1, _text(KITCHEN)), Room("Bathroom", 2, _text(BATH))]
        events.notify(RoomsEvent("m1", rooms))
        await _settle(hass)
        assert "getMajorMap" not in names()  # rooms all whole: still nothing
        # A room cut short (#5): the map image is asked for, once.
        cut = Room("Lounge", 3, _text(_cut(_dense(LOUNGE, start=2))))
        events.notify(RoomsEvent("m1", [*rooms, cut]))
        await _settle(hass)
        caps = device.capabilities.map
        image = caps is not None and caps.major is not None and caps.minor is not None
        assert names().count("getMajorMap") == (1 if image else 0)

        async def call(domain: str, service: str, **data) -> list:
            before = len(sent)
            await hass.services.async_call(
                domain, service, {"entity_id": vacuum, **data}, blocking=True
            )
            return sent[before:]

        (start,) = await call("vacuum", "start")
        assert start._args["act"] == "start"
        # Sent back to its dock in the middle of a job: start carries on with it.
        events.notify(CleanJobEvent(active=True, kind="spotArea", motion="pause", rooms=(1,)))
        await _settle(hass)
        (resume,) = await call("vacuum", "start")
        assert resume._args["act"] == "resume"
        # Rooms asked meanwhile: the paused job is stopped first, then the new one starts.
        stop, *refresh, rooms_job = await call(DOMAIN, "clean_rooms", rooms=["Bathroom"])
        assert stop._args["act"] == "stop"
        assert refresh  # the robot's state, to know when it has stopped
        assert rooms_job._args["act"] == "start"
        assert "2" in json.dumps(rooms_job._args)
        events.notify(CleanJobEvent(active=False))
        events.notify(StateEvent(State.IDLE))
        await _settle(hass)
        (zone,) = await call(DOMAIN, "clean_zone", zone=[0, 0, 2, 2])
        assert "2000" in json.dumps(zone._args)
        for service in ("pause", "stop", "return_to_base", "locate"):
            assert await call("vacuum", service), service

        # The robot pushes its clean info: the card shows the job it reports.
        device._handle_message(
            "onCleanInfo",
            {
                "header": {},
                "body": {
                    "data": {
                        "trigger": "app",
                        "state": "clean",
                        "cleanState": {"type": "spotArea", "content": "1,2", "motionState": "working"},
                    }
                },
            },
        )
        await _settle(hass)
        assert entry.runtime_data.map_data["d1"].as_dict()["job"]["rooms"] == [1, 2]
        assert hass.states.get(vacuum).state == "cleaning"

        assert await hass.config_entries.async_unload(entry.entry_id)
        await _settle(hass)
        assert entry.state is ConfigEntryState.NOT_LOADED

    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]


def test_multi_map_entities_of_single_map_robots_are_forgotten() -> None:
    """The multi-map switch and active-map select of a vac max are removed from the registry."""
    from unittest.mock import MagicMock, patch

    from custom_components.yeedi import _forget_multi_map_entities

    single, multi = MagicMock(), MagicMock()
    single.device_info = {"did": "A"}
    single.capabilities.map.multi_state = None
    multi.device_info = {"did": "B"}
    controller = MagicMock(devices=[single, multi])
    controller.has_multi_map = lambda device: device is multi
    registry = MagicMock()
    registry.async_get_entity_id.side_effect = lambda platform, domain, uid: {
        ("switch", "A_multi_map"): "switch.a_multi_map",
    }.get((platform, uid))
    with patch("custom_components.yeedi.er.async_get", return_value=registry):
        _forget_multi_map_entities(MagicMock(), controller)
    registry.async_remove.assert_called_once_with("switch.a_multi_map")


async def test_single_map_robots_are_found_by_asking_them() -> None:
    """A robot that leaves getMultiMapState unanswered but answers the battery is single-map."""
    from unittest.mock import MagicMock

    from deebot_client.events import MultimapStateEvent

    from custom_components.yeedi.const import CONF_SINGLE_MAP

    def robot(did: str, *, multi: bool, battery: bool, seen: bool = False) -> MagicMock:
        device = MagicMock()
        device.device_info = {"did": did, "nick": did}
        get_multi, get_battery = object(), object()
        device.capabilities.map.multi_state.get = [get_multi]
        device.capabilities.battery.get = [get_battery]
        device.events.get_last_event = lambda event: (
            object() if seen and event is MultimapStateEvent else None
        )
        asked: list = []

        async def execute(command) -> dict:
            asked.append(command)
            return {"ret": "ok"} if (multi if command is get_multi else battery) else {}

        device.execute_command = execute
        device.asked = asked
        return device

    silent = robot("single", multi=False, battery=True)  # answers, but not this command
    answers = robot("multi", multi=True, battery=True)
    offline = robot("offline", multi=False, battery=False)  # nothing known: left alone
    seen = robot("seen", multi=False, battery=True, seen=True)  # answered at start-up
    known = robot("known", multi=False, battery=True)  # found at an earlier start

    controller = YeediController.__new__(YeediController)
    controller._devices = [silent, answers, offline, seen, known]  # noqa: SLF001
    controller._entry = MagicMock(data={"x": 1, CONF_SINGLE_MAP: ["known"]})  # noqa: SLF001
    controller._hass = MagicMock()  # noqa: SLF001

    assert controller.has_multi_map(silent)
    assert not controller.has_multi_map(known)
    await controller.async_detect_single_map(delay=0)

    update = controller._hass.config_entries.async_update_entry  # noqa: SLF001
    assert update.call_args.kwargs["data"] == {"x": 1, CONF_SINGLE_MAP: ["known", "single"]}
    assert seen.asked == [] and known.asked == []  # no needless command

    # Nothing new: the entry is left alone (no reload).
    update.reset_mock()
    controller._devices = [answers, offline]  # noqa: SLF001
    await controller.async_detect_single_map(delay=0)
    update.assert_not_called()


async def test_entry_reloads_only_for_what_its_entities_are_built_from() -> None:
    """New account credentials do not reload the entry; options and single-map robots do."""
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.yeedi import _async_options_updated, _reload_key
    from custom_components.yeedi.const import CONF_ACCOUNT_CREDENTIALS, CONF_SINGLE_MAP

    entry = MagicMock(entry_id="E", options={"station": False}, data={"username": "me"})
    entry.runtime_data = MagicMock(reload_key=_reload_key(entry))
    hass = MagicMock()
    hass.config_entries.async_reload = AsyncMock()

    entry.data = {**entry.data, CONF_ACCOUNT_CREDENTIALS: {"token": "new"}}
    await _async_options_updated(hass, entry)
    hass.config_entries.async_reload.assert_not_called()

    entry.options = {"station": True}
    await _async_options_updated(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with("E")

    hass.config_entries.async_reload.reset_mock()
    entry.runtime_data.reload_key = _reload_key(entry)
    entry.data = {**entry.data, CONF_SINGLE_MAP: ["did1"]}
    await _async_options_updated(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with("E")


async def test_diagnostics_hide_the_single_map_robots(hass) -> None:
    """The entry keeps robot identifiers (single_map): never in the diagnostics."""
    from importlib import metadata
    from unittest.mock import MagicMock

    from custom_components.yeedi.const import CONF_SINGLE_MAP
    from custom_components.yeedi.diagnostics import async_get_config_entry_diagnostics
    from custom_components.yeedi.robot_log import RobotLog

    entry = MagicMock(data={"country": "FR", CONF_SINGLE_MAP: ["secret-did-1", "secret-did-2"]})
    entry.runtime_data = MagicMock(devices=[], robot_log=RobotLog())
    entry.runtime_data.robot_log.command(
        {"userid": "secret-user", "todo": "GetGlobalDeviceList"},
        {"code": 0, "devices": [{"did": "secret-did-1", "class": "aaxesz", "company": "eco-ng"}]},
    )
    dump = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(dump, default=str)
    assert "secret-did" not in text and "secret-user" not in text
    assert dump["single_map_robots"] == 2
    assert dump["entry"]["country"] == "FR"
    # The deebot-client that runs, which may be newer than the one the manifest asks.
    assert dump["deebot_client"] == metadata.version("deebot-client")
    lists = dump["account_device_lists"]
    assert lists["GetGlobalDeviceList"]["robots"] == 1
    assert lists["GetGlobalDeviceList"]["classes"] == ["aaxesz"]
