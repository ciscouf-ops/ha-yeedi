"""Commands that fall back to another one when the robot answers "rcp not support"."""

from __future__ import annotations

from deebot_client.commands import StationAction
from deebot_client.models import CleanAction, CleanMode
from deebot_client.message import HandlingState

from custom_components.yeedi.commands import (
    CleanAreaOrCleanAreaV2,
    CleanAreaV2OrCleanArea,
    CleanOrCleanV2,
    CleanV2OrClean,
    SpotAreaOrFreeCleanV2,
    StationActionOrEmptyDustbin,
)

from .conftest import FakeEventBus


def _response(code: int, msg: str) -> dict:
    return {"ret": "ok", "resp": {"header": {}, "body": {"code": code, "msg": msg}}}


NOT_SUPPORTED = _response(20003, "rcp not support")
UNKNOWN_TYPE = _response(20011, "unknown type")
OK = _response(0, "ok")


def test_clean_falls_back_to_clean_v2() -> None:
    result = CleanOrCleanV2(CleanAction.START)._handle_response(FakeEventBus(), NOT_SUPPORTED)
    assert result.state == HandlingState.SUCCESS
    (fallback,) = result.requested_commands
    assert fallback.NAME == "clean_V2"
    assert fallback._args == {"act": "start", "content": {"type": "auto"}}


def test_clean_ok_or_other_error_has_no_fallback() -> None:
    command = CleanOrCleanV2(CleanAction.PAUSE)
    assert command.NAME == "clean"
    ok = command._handle_response(FakeEventBus(), OK)
    assert ok.state == HandlingState.SUCCESS
    assert not ok.requested_commands
    busy = command._handle_response(FakeEventBus(), _response(30000, "busy"))
    assert busy.state == HandlingState.FAILED
    assert not busy.requested_commands


def test_clean_area_falls_back_to_clean_area_v2() -> None:
    command = CleanAreaOrCleanAreaV2(CleanMode.SPOT_AREA, [1, 3], 2)
    assert command._args["content"] == "1,3"
    result = command._handle_response(FakeEventBus(), NOT_SUPPORTED)
    (fallback,) = result.requested_commands
    assert fallback.NAME == "clean_V2"
    assert fallback._args["content"]["value"] == "1,3"


def test_station_action_falls_back_to_set_auto_empty() -> None:
    command = StationActionOrEmptyDustbin(StationAction.EMPTY_DUSTBIN)
    assert command.NAME == "stationAction"
    result = command._handle_response(FakeEventBus(), NOT_SUPPORTED)
    (fallback,) = result.requested_commands
    assert fallback.NAME == "setAutoEmpty"
    assert fallback._args == {"act": "start"}


async def test_fallback_runs_through_deebot_client(monkeypatch) -> None:
    """End to end: deebot-client sends the fallback after a "not supported" answer."""
    sent: list[str] = []

    async def fake_request(self, authenticator, device_info):
        sent.append(self.NAME)
        return NOT_SUPPORTED if self.NAME == "clean" else OK

    from deebot_client.command import Command

    monkeypatch.setattr(Command, "_execute_api_request", fake_request)
    bus = FakeEventBus()
    bus.get_last_event = lambda _event: None  # robot idle: start, not resume
    result = await CleanOrCleanV2(CleanAction.START).execute(
        None, {"class": "h041es", "did": "x"}, bus
    )
    assert sent == ["clean", "clean_V2"]
    assert result.device_reached


def test_clean_v2_first_falls_back_to_clean() -> None:
    """Unknown models: clean_V2 first, clean if the robot does not know it."""
    command = CleanV2OrClean(CleanAction.START)
    assert command.NAME == "clean_V2"
    (fallback,) = command._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert fallback.NAME == "clean"
    assert fallback._args == {"act": "start", "type": "auto"}
    area = CleanAreaV2OrCleanArea(CleanMode.SPOT_AREA, [4], 1)
    assert area.NAME == "clean_V2"
    (fallback,) = area._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert (fallback.NAME, fallback._args["content"]) == ("clean", "4")



def test_spot_area_refused_falls_back_to_free_clean() -> None:
    """M12, M16, unknown models: spotArea first, freeClean when it is refused (#9)."""
    from custom_components.yeedi.hardware import (
        _m12_pro_plus,
        _m16_infinity,
        experimental_device_info,
    )

    for info in (_m12_pro_plus(), _m16_infinity(), experimental_device_info()):
        assert info.capabilities.clean.action.area is SpotAreaOrFreeCleanV2
    area = SpotAreaOrFreeCleanV2(CleanMode.SPOT_AREA, [8, 3], 1)
    assert area._args["content"] == {"type": "spotArea", "value": "8,3"}
    # Where spotArea works, nothing else is sent.
    assert not area._handle_response(FakeEventBus(), OK).requested_commands
    for refusal in (UNKNOWN_TYPE, NOT_SUPPORTED):
        (fallback,) = area._handle_response(FakeEventBus(), refusal).requested_commands
        assert fallback.NAME == "clean_V2"
        assert fallback._args["content"] == {"type": "freeClean", "value": "1,8;1,3"}
    # Then the older clean, if the robot does not know clean_V2 at all.
    (last,) = fallback._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert last.NAME == "clean"


def test_custom_area_refused_falls_back_to_clean() -> None:
    """A zone (customArea) never becomes freeClean."""
    area = SpotAreaOrFreeCleanV2(CleanMode.CUSTOM_AREA, [0, 0, 100, 100], 1)
    (fallback,) = area._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert fallback.NAME == "clean"


def test_two_passes_reach_every_robot_family() -> None:
    """The card's x2: count on clean_V2 (as the app sends it), in each freeClean pair."""
    from custom_components.yeedi.commands import PlanSpotAreaV2

    one = SpotAreaOrFreeCleanV2(CleanMode.SPOT_AREA, [6, 7], 1)
    assert "count" not in one._args["content"]  # a single pass is sent as before
    two = SpotAreaOrFreeCleanV2(CleanMode.SPOT_AREA, [6, 7], 2)
    assert two._args["content"]["count"] == 2
    (free,) = two._handle_response(FakeEventBus(), UNKNOWN_TYPE).requested_commands
    assert free._args["content"] == {"type": "freeClean", "value": "2,6;2,7"}
    zone = SpotAreaOrFreeCleanV2(CleanMode.CUSTOM_AREA, [0, 0, 1000, 1000], 2)
    assert zone._args["content"]["count"] == 2
    assert PlanSpotAreaV2(CleanMode.SPOT_AREA, [6], 2)._args["content"]["count"] == 2
    old = CleanAreaOrCleanAreaV2(CleanMode.SPOT_AREA, [6], 2)
    assert old._args["count"] == 2
    (v2,) = old._handle_response(FakeEventBus(), NOT_SUPPORTED).requested_commands
    assert v2._args["content"]["count"] == 2


# The yeedi cube (6r6dbt, issue #15) answers this to the commands it does not know:
# the cloud says ok, the robot sent nothing back.
NO_ANSWER = {"ret": "ok", "resp": None, "id": "Kizv", "payloadType": "j"}


def test_no_answer_from_the_robot_runs_the_fallback() -> None:
    """A cube emptying its station: stationAction unanswered, setAutoEmpty sent."""
    command = StationActionOrEmptyDustbin(StationAction.EMPTY_DUSTBIN)
    result = command._handle_response(FakeEventBus(), NO_ANSWER)
    assert result.state == HandlingState.SUCCESS
    (fallback,) = result.requested_commands
    assert fallback.NAME == "setAutoEmpty"
    # And a cleaning sent with clean_V2 first, as on the cube, goes on with clean.
    result = CleanV2OrClean(CleanAction.START)._handle_response(FakeEventBus(), NO_ANSWER)
    (fallback,) = result.requested_commands
    assert fallback.NAME == "clean"


def test_no_answer_counts_as_a_fallback_used() -> None:
    """The vacuum must not watch for an ignored start: the other way was just sent."""
    from custom_components.yeedi.commands import fallback_was_used

    assert fallback_was_used(NO_ANSWER)
    assert not fallback_was_used(OK)
    assert not fallback_was_used({"ret": "ok", "resp": {"header": {}, "body": {}}})
