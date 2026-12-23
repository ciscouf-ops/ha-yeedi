"""The last exchanges with each robot, in the diagnostics."""

from __future__ import annotations

from unittest.mock import MagicMock

from deebot_client.models import DeviceInfo
from homeassistant.components.diagnostics import async_redact_data

from custom_components.yeedi.device import YeediDevice
from custom_components.yeedi.diagnostics import TO_REDACT
from custom_components.yeedi.hardware import yeedi_950_capabilities
from custom_components.yeedi.robot_log import RobotLog


def _request(name: str, data=None) -> dict:
    return {
        "cmdName": name,
        "payload": {"header": {"pri": "1"}, "body": {"data": data or {}}},
        "payloadType": "j",
        "td": "q",
        "toId": "did1",
        "toRes": "res",
        "toType": "aaxesz",
    }


def _answer(code: int, msg: str = "ok", data=None) -> dict:
    body = {"code": code, "msg": msg}
    if data is not None:
        body["data"] = data
    return {"ret": "ok", "resp": {"header": {}, "body": body}, "id": "x"}


def test_commands_and_answers_are_kept() -> None:
    log = RobotLog()
    log.command(_request("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": "1,6"}}), _answer(20003, "unknow type"))
    log.command(_request("getNetInfo"), _answer(0, data={"ip": "192.168.1.5", "ssid": "home", "rssi": "-50", "mac": "aa:bb"}))
    log.command(_request("getBattery"), {"ret": "fail", "errno": 4200, "debug": "wait for response timed out"})
    log.command(_request("getStats"), None, TimeoutError())
    (refused, net, timeout, error) = log.dump("did1")["last"]
    assert refused["command"] == "clean_V2"
    assert refused["sent"]["content"]["type"] == "freeClean"
    assert (refused["code"], refused["msg"]) == (20003, "unknow type")
    assert (timeout["errno"], timeout["msg"]) == (4200, "wait for response timed out")
    assert error["error"] == "TimeoutError"
    # Personal values go with the redaction of the diagnostics.
    redacted = async_redact_data(log.dump("did1"), TO_REDACT)
    assert redacted["last"][1]["data"]["ip"] == "**REDACTED**"
    assert redacted["last"][1]["data"]["ssid"] == "**REDACTED**"
    assert net["data"]["rssi"] == "-50"
    # Requests that are not robot commands are ignored.
    log.command({"todo": "GetGlobalDeviceList"}, {"code": 0})
    assert len(log.dump("did1")["last"]) == 4


def test_map_traffic_is_only_counted() -> None:
    log = RobotLog()
    for _ in range(3):
        log.command(_request("getPos"), _answer(0, data={"deebotPos": {"x": 1, "y": 2}}))
    log.command(_request("getMapSubSet", {"mid": "1", "mssid": "3"}), _answer(0, data={"value": "x" * 3000}))
    dump = log.dump("did1")
    assert dump["last"] == []
    assert dump["map_and_position_counts"]["getPos"]["count"] == 3
    assert dump["map_and_position_counts"]["getMapSubSet"]["last_code"] == 0


def test_long_answers_are_cut_and_only_the_last_kept() -> None:
    log = RobotLog()
    for i in range(80):
        log.command(_request("getError"), _answer(0, data={"code": [i], "text": "x" * 1000}))
    last = log.dump("did1")["last"]
    assert len(last) == 60
    assert isinstance(last[-1]["data"], str) and len(last[-1]["data"]) <= 501


async def test_device_keeps_what_the_robot_pushes() -> None:
    log = RobotLog()
    api = {"did": "did1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    device = YeediDevice(DeviceInfo(api, yeedi_950_capabilities()), MagicMock(), log)
    device._handle_message("onError", b'{"header":{},"body":{"data":{"code":[102]}}}')
    device._handle_message("onPos", b'{"header":{},"body":{"data":{"deebotPos":{"x":1,"y":2}}}}')
    device._handle_message("onCleanInfo", b'{"header":{},"body":{"data":{"state":"idle"}}}')
    dump = log.dump("did1")
    assert [e["message"] for e in dump["last"]] == ["onError", "onCleanInfo"]
    assert dump["last"][0]["data"] == {"code": [102]}
    assert dump["map_and_position_counts"]["onPos"]["count"] == 1
    assert dump["map_and_position_counts"]["onPos"]["last_shape"] == {"deebotPos": {"x": "int", "y": "int"}}
    # The robot pushes its position: the map card need not ask for it.
    assert device.position_pushed_at is not None
    await device.events.teardown()


async def test_no_position_pushed_until_the_robot_pushes_one() -> None:
    api = {"did": "did1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    device = YeediDevice(DeviceInfo(api, yeedi_950_capabilities()), MagicMock())
    device._handle_message("onBattery", b'{"header":{},"body":{"data":{"value":100}}}')
    assert device.position_pushed_at is None
    device._handle_message("onPos_V2", b'{"header":{},"body":{"data":{"deebotPos":{"x":1,"y":2}}}}')
    assert device.position_pushed_at is not None
    await device.events.teardown()


def test_map_answers_keep_their_shape_only() -> None:
    """What a model sends for its rooms, without a room name or a coordinate."""
    log = RobotLog()
    rooms = [["1", "Kitchen", "11", "", "", "", "", "", ""], ["2", "", "3", "", "", "", "", "", ""]]
    log.command(_request("getMapSet_V2", {"mid": "7", "type": "ar"}), _answer(0, data={"mid": "7", "subsets": rooms}))
    log.command(_request("getMapSet"), {"ret": "ok", "resp": None})  # the cube: no answer
    log.message("did1", "onMapSet_V2", {"mid": "7", "subsets": "eJzT1dXVAQ=="})
    counts = log.dump("did1")["map_and_position_counts"]
    assert counts["getMapSet_V2"]["last_shape"] == {"mid": "str[1]", "subsets": [2, [9, "str[1]"]]}
    assert counts["getMapSet"]["last_shape"] == "NoneType"
    assert counts["onMapSet_V2"]["last_shape"] == {"mid": "str[1]", "subsets": "str[12]"}
    assert "Kitchen" not in str(counts)


def test_the_account_device_lists_are_summed_up() -> None:
    """Issue #12: why an account seems empty, without the account in the file."""
    log = RobotLog()
    robots = [
        {"did": "d1", "class": "aaxesz", "company": "eco-ng", "nick": "Robbie"},
        {"did": "d2", "class": "aaxesz", "company": "eco-ng"},
    ]
    log.command({"userid": "u1", "todo": "GetGlobalDeviceList"}, {"code": 0, "devices": robots})
    log.command({"userid": "u1", "todo": "GetDeviceList"}, {"result": "fail", "errno": "1003", "error": "no permission"})
    lists = log.device_lists()
    assert lists["GetGlobalDeviceList"]["robots"] == 2
    assert lists["GetGlobalDeviceList"]["classes"] == ["aaxesz"]
    assert lists["GetGlobalDeviceList"]["companies"] == ["eco-ng"]
    assert lists["GetDeviceList"]["no_device_list"] is True
    assert lists["GetDeviceList"]["keys"] == ["errno", "error", "result"]
    assert (lists["GetDeviceList"]["errno"], lists["GetDeviceList"]["error"]) == ("1003", "no permission")
    assert "d1" not in str(lists) and "Robbie" not in str(lists) and "u1" not in str(lists)
    log.command({"userid": "u1", "todo": "GetDeviceList"}, None, TimeoutError())
    assert log.device_lists()["GetDeviceList"]["error"] == "TimeoutError"
    # No robot list ends up among the exchanges of a robot.
    assert log.dump("d1")["last"] == []


async def test_what_the_integration_adds_never_stops_deebot_client() -> None:
    """A message the integration cannot read is still handled by deebot-client."""
    from unittest.mock import patch

    from deebot_client.events import StateEvent
    from deebot_client.models import State

    api = {"did": "did1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    device = YeediDevice(DeviceInfo(api, yeedi_950_capabilities()), MagicMock(), RobotLog())
    with patch.object(YeediDevice, "_read_message", side_effect=RuntimeError("unexpected")):
        device._handle_message("onCleanInfo", b'{"header":{},"body":{"data":{"state":"idle"}}}')
    assert device.events.get_last_event(StateEvent) == StateEvent(State.IDLE)
    await device.events.teardown()


def test_identifiers_are_redacted_in_an_answer_cut_short() -> None:
    """A long answer is kept as text: its identifiers must be gone before that."""
    log = RobotLog()
    log.message(
        "did1",
        "onFwBuryPoint-bd_basicinfo",
        {"sn": "E0123456789", "net": {"mac": "aa:bb:cc:dd:ee:ff", "ssid": "MyWifi"}, "pad": "x" * 600},
    )
    text = str(log.dump("did1"))
    assert "E0123456789" not in text
    assert "aa:bb:cc:dd:ee:ff" not in text
    assert "MyWifi" not in text
    assert "REDACTED" in text


def test_an_exchange_repeated_as_is_is_kept_once() -> None:
    """The battery asked every minute on the dock must not push out a refused start."""
    log = RobotLog()
    log.command(_request("clean_V2", {"act": "start"}), _answer(20003, "unknow type"))
    for _ in range(200):
        log.command(_request("getBattery"), _answer(0, data={"value": 100, "isLow": 0}))
    log.command(_request("getBattery"), _answer(0, data={"value": 99, "isLow": 0}))
    (refused, battery, lower) = log.dump("did1")["last"]
    assert refused["command"] == "clean_V2"
    assert battery["times"] == 200
    assert battery["until"] >= battery["at"]
    assert lower["data"]["value"] == 99
    assert "times" not in lower


def test_firmware_telemetry_does_not_push_out_the_exchanges() -> None:
    log = RobotLog()
    log.command(_request("clean"), _answer(0))
    for i in range(100):
        log.message("did1", "onFwBuryPoint", {"content": f"sysinfo {i}"})
    dump = log.dump("did1")
    assert [e["command"] for e in dump["last"]] == ["clean"]
    assert len(dump["telemetry"]) == 6
    assert dump["telemetry"][-1]["data"]["content"] == "sysinfo 99"
