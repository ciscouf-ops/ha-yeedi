"""Model table sanity checks."""

from unittest.mock import MagicMock

from deebot_client import hardware as dc_hardware

from deebot_client.commands import StationAction

from custom_components.yeedi.commands import EmptyDustbin
from custom_components.yeedi.hardware import YEEDI_MODELS, model_name, register_yeedi_models


def test_models_registered_without_shadowing_native_sheets() -> None:
    register_yeedi_models()
    for class_ in YEEDI_MODELS:
        assert class_ in dc_hardware._DEVICES  # noqa: SLF001
        assert class_ not in dc_hardware._NOT_FOUND  # noqa: SLF001
    # The Floor 3 family ships with deebot-client: we must not override it.
    for class_ in ("t5e5o6", "kd0una", "t6kipw", "u3bsxq", "rwp09o"):
        assert class_ not in YEEDI_MODELS


def test_station_follows_dock_kind() -> None:
    register_yeedi_models()
    for class_, (_name, dock) in YEEDI_MODELS.items():
        caps = dc_hardware._DEVICES[class_].capabilities  # noqa: SLF001
        assert (caps.station is not None) == (dock == "empty")


def test_model_name() -> None:
    assert model_name("04z443") == "yeedi vac max"
    assert model_name("zzzzzz") is None


def test_vac_station_empties_with_set_auto_empty() -> None:
    register_yeedi_models()
    station = dc_hardware._DEVICES["mnx7f4"].capabilities.station  # noqa: SLF001
    command = station.action.execute(StationAction.EMPTY_DUSTBIN)
    assert isinstance(command, EmptyDustbin)
    assert command.NAME == "setAutoEmpty"
    assert command._args == {"act": "start"}  # noqa: SLF001
    assert station.auto_empty.types == ()
    # The other models keep stationAction and the frequencies.
    other = dc_hardware._DEVICES["04z443"].capabilities.station  # noqa: SLF001
    assert not isinstance(other.action.execute(StationAction.EMPTY_DUSTBIN), EmptyDustbin)
    assert other.auto_empty.types


def test_m16_infinity_uses_the_t90_omni_sheet() -> None:
    register_yeedi_models()
    m16 = dc_hardware._DEVICES["4e64gs"]  # noqa: SLF001
    assert m16.capabilities.station is not None
    assert m16.capabilities.water is not None
    assert model_name("4e64gs") == "yeedi M16 Infinity"


def test_vac_2_pro_cleans_with_clean_v2_first() -> None:
    """Issue #9: the vac 2 pro answered "ok" to ``clean`` and stayed on its dock."""
    from deebot_client.commands.json.clean import CleanAction, CleanMode

    register_yeedi_models()
    vac2 = dc_hardware._DEVICES["aaxesz"].capabilities.clean.action  # noqa: SLF001
    assert vac2.command(CleanAction.START).NAME == "clean_V2"
    assert vac2.area(CleanMode.SPOT_AREA, [8], 1).NAME == "clean_V2"
    # Rooms as spotArea with the full payload of the app: spotArea alone cleaned the
    # whole house, freeClean was refused ("unknow type") and clean was ignored.
    area = vac2.area(CleanMode.SPOT_AREA, [8, 3], 1)
    assert area._args == {  # noqa: SLF001
        "act": "start",
        "content": {"type": "spotArea", "value": "8,3", "count": 1, "donotClean": ""},
        "mode": "",
        "router": "plan",
    }
    refused = {"ret": "ok", "resp": {"body": {"code": 20003, "msg": "unknow type"}}}
    (fallback,) = area._handle_response(MagicMock(), refused).requested_commands  # noqa: SLF001
    assert fallback._args["content"] == {"type": "freeClean", "value": "1,8;1,3"}  # noqa: SLF001
    for class_ in ("9t30w8", "6r6dbt"):  # vac 2 and cube: same order
        action = dc_hardware._DEVICES[class_].capabilities.clean.action  # noqa: SLF001
        assert action.command(CleanAction.START).NAME == "clean_V2"
    # The vac max keeps clean first.
    vac_max = dc_hardware._DEVICES["04z443"].capabilities.clean.action  # noqa: SLF001
    assert vac_max.command(CleanAction.START).NAME == "clean"


def test_vac_max_has_no_multi_map() -> None:
    """The vac max does not answer getMultiMapState: no multi-map capability there."""
    register_yeedi_models()
    assert dc_hardware._DEVICES["04z443"].capabilities.map.multi_state is None  # noqa: SLF001
    assert dc_hardware._DEVICES["aaxesz"].capabilities.map.multi_state is not None  # noqa: SLF001


def test_cube_asks_its_rooms_with_get_map_set_v2() -> None:
    """The yeedi cube (#15) leaves getMapSet unanswered: its rooms come from getMapSet_V2,
    at start (after getMapInfo_V2) and whenever it pushes onMapSet_V2."""
    from deebot_client.events import LifeSpan
    from deebot_client.models import CleanMode
    from deebot_client.events.map import MapSetType
    from deebot_client.message import HandlingState
    from deebot_client.messages.json import MESSAGES

    from custom_components.yeedi.commands import GetMapTraceOrInfo

    from .conftest import FakeEventBus

    register_yeedi_models()
    caps = dc_hardware._DEVICES["6r6dbt"].capabilities  # noqa: SLF001
    assert caps.map.set.execute("100000001", MapSetType.ROOMS).NAME == "getMapSet_V2"
    # A room cleaning as the app sends it to the cube: type and rooms, nothing else.
    room = caps.clean.action.area(CleanMode.SPOT_AREA, [4], 1)
    assert room.NAME == "clean_V2"
    assert room._args == {"act": "start", "content": {"type": "spotArea", "value": "4"}}
    two = caps.clean.action.area(CleanMode.SPOT_AREA, [4, 7], 2)
    assert two._args["content"] == {"type": "spotArea", "value": "4,7", "count": 2}
    # The vac 2 pro keeps the full payload it needs (#9).
    pro = dc_hardware._DEVICES["aaxesz"].capabilities.clean.action.area(CleanMode.SPOT_AREA, [4], 1)  # noqa: SLF001
    assert pro._args["content"]["donotClean"] == "" and pro._args["router"] == "plan"
    (get_info,) = caps.map.rooms.get
    result = get_info._handle_response(
        FakeEventBus(),
        {"ret": "ok", "resp": {"header": {}, "body": {"code": 0, "data": {"mid": "100000001"}}}},
    )
    assert result.state == HandlingState.SUCCESS
    (follow_up,) = result.requested_commands
    assert follow_up.NAME == "getMapSet_V2"
    assert follow_up._args == {"mid": "100000001", "type": "ar"}
    # The other yeedi keep getMapSet (the vac 2 pro answers it, #9).
    other = dc_hardware._DEVICES["aaxesz"].capabilities  # noqa: SLF001
    assert other.map.set.execute("1", MapSetType.ROOMS).NAME == "getMapSet"
    # The cube has a mop pad among its consumables; the vac 2 pro has not.
    assert LifeSpan.ROUND_MOP in caps.life_span.types
    assert LifeSpan.ROUND_MOP not in other.life_span.types
    # The trace the cube and the vac 2 pro push is read by ha-yeedi's reader.
    assert MESSAGES["onMapTrace"] is GetMapTraceOrInfo


def test_pushed_trace_with_info_is_accepted() -> None:
    """onMapTrace_V2 as the cube pushes it (#15): no "Could not parse"."""
    from deebot_client.message import HandlingState

    from custom_components.yeedi.commands import GetMapTraceOrInfo

    from .conftest import FakeEventBus

    data = {"mid": "100000001", "batid": "plcfcj", "type": "0", "serial": 1, "index": 0,
            "infoSize": 13, "info": "XQAABAANAAAAAC2WwEIAXv+ORhXbPvlSbkA="}
    result = GetMapTraceOrInfo.handle(FakeEventBus(), {"header": {}, "body": {"data": data}})
    assert result.state == HandlingState.SUCCESS


# getMapSet_V2 as the cube answered it (debug log of issue #15): 9 fields per room.
CUBE_SUBSETS = (
    "XQAABAAZAwAAAC2WwEHwYhHYORVb9ntoT9dnw3rjVByWym4y4zTzCDH2fRj0ZaON0bHraalhmrD0B5T47WIRz/"
    "KnlOvYOcaTFJfwOHTLaYM0KIC1bRdgHIwAUE8nCiLBLtEdY/eJHnUqrxC87CC/vLPBNq4qvD/xsA/E1dIqQIlIgUBq"
    "55apVky7F8CguOl99H8Xk9Lt159Qe2oT3V39Zb8sYZGjWAoCNEXX5vk3QCM3OBHtKLdxUIIgYz2uBsA31e3dOPJpt"
    "iyv/mc/IRGPkqP6ZUroL+0uRVob6Mg+6CUW9vMChsUEHRGQAcedsQGA8uSAmWmbl0+NwVfBWjejuUtIy/qzKTGBDse"
    "Mlx6G4t0E8KokYUf9UXF/Xp2VHMgzs/du6fh3VdnVYLe7shtPfh4oQv5ssaT6wtgb3iSnoA=="
)


def test_cube_rooms_with_nine_fields_give_their_names() -> None:
    """The cube's rooms: the app's name, or the type's name for a room without one."""
    from deebot_client.events import RoomsEvent
    from deebot_client.message import HandlingState

    from custom_components.yeedi.commands import GetYeediMapSetV2

    from .conftest import FakeEventBus

    bus = FakeEventBus()
    body = {"code": 0, "msg": "ok", "data": {"mid": "100000001", "type": "ar", "batid": "kqfexb",
                                             "serial": 1, "index": 1, "subsets": CUBE_SUBSETS}}
    result = GetYeediMapSetV2("100000001").handle(bus, {"header": {}, "body": body})
    assert result.state == HandlingState.SUCCESS
    assert not result.requested_commands  # no getMapSubSet: the outlines come with onMapInfo_V2
    (event,) = [e for e in bus.notified if isinstance(e, RoomsEvent)]
    names = {room.id: room.name for room in event.rooms}
    assert names[0] == "Salle de bains1"
    assert names[7] == "Cuisine1"
    assert names[8] == "Vestiaire1"  # type 15: custom name
    assert names[3] == "Corridor"  # no name in the app: type 12
    assert names[5] == ""  # type 16, unknown: the card shows its number
    assert len(names) == 12


def test_declared_robots_fall_back_to_get_map_set_v2_when_unanswered() -> None:
    """A yeedi declared on a best-effort basis (vac 2, mop station): getMapSet first,
    getMapSet_V2 if the robot leaves it unanswered, as the cube did (#15)."""
    from deebot_client.events.map import MapSetType
    from deebot_client.message import HandlingState

    from custom_components.yeedi.commands import GetMapSetOrV2

    from .conftest import FakeEventBus

    register_yeedi_models()
    caps = dc_hardware._DEVICES["9t30w8"].capabilities  # noqa: SLF001
    command = caps.map.set.execute("1", MapSetType.ROOMS)
    assert isinstance(command, GetMapSetOrV2) and command.NAME == "getMapSet"
    result = command._handle_response(FakeEventBus(), {"ret": "ok", "resp": None, "id": "x", "payloadType": "j"})
    assert result.state == HandlingState.SUCCESS
    (fallback,) = result.requested_commands
    assert fallback.NAME == "getMapSet_V2"
    assert fallback._args == {"mid": "1", "type": "ar"}
    # And after getMapInfo_V2, the same first command.
    (get_info,) = caps.map.rooms.get
    chained = get_info._handle_response(
        FakeEventBus(),
        {"ret": "ok", "resp": {"header": {}, "body": {"code": 0, "data": {"mid": "1"}}}},
    )
    assert chained.requested_commands[0].NAME == "getMapSet"


def test_experimental_and_t90_robots_read_rooms_with_the_yeedi_reader() -> None:
    """Unknown models (M16 base) and the M12 Pro+ read 9-field rooms too."""
    from deebot_client.events.map import MapSetType

    from custom_components.yeedi.commands import GetYeediMapSetV2

    register_yeedi_models()
    for class_ in ("4e64gs", "6801mm"):
        caps = dc_hardware._DEVICES[class_].capabilities  # noqa: SLF001
        assert isinstance(caps.map.set.execute("1", MapSetType.ROOMS), GetYeediMapSetV2)


def test_m12_pro_gen2_is_known_on_the_m16_base() -> None:
    """The M12 Pro Gen2 (8a5jkt, #13) answers like the M16: same sheet, no longer experimental."""
    register_yeedi_models()
    gen2 = dc_hardware._DEVICES["8a5jkt"]  # noqa: SLF001
    m16 = dc_hardware._DEVICES["4e64gs"]  # noqa: SLF001
    assert gen2.capabilities.life_span.types == m16.capabilities.life_span.types
    assert gen2.capabilities.station is not None
    assert model_name("8a5jkt") == "yeedi M12 Pro Gen2"
