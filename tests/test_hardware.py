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
