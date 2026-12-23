"""yeedi M12 Pro+ (class 6801mm) and the lifespan fallback.

The answers below are the ones of a real M12 Pro+ (firmware 1.70.0).
"""

from __future__ import annotations

from deebot_client import hardware as dc_hardware
from deebot_client.events import LifeSpan, LifeSpanEvent
from deebot_client.message import HandlingState
from deebot_client.models import CleanAction

from custom_components.yeedi import button, sensor
from custom_components.yeedi.commands import GetLifeSpanOrEach
from custom_components.yeedi.entity import get_supported_entities
from custom_components.yeedi.hardware import (
    experimental_device_info,
    model_name,
    register_yeedi_models,
)

from .conftest import FakeDevice, FakeEventBus

REFUSED = {
    "ret": "ok",
    "resp": {
        "header": {"fwVer": "1.70.0"},
        "body": {"code": 20004, "msg": "call ManipulateFavoriteMap service error"},
    },
}


def _answer(*components: tuple[str, int, int]) -> dict:
    data = [{"type": t, "left": left, "total": total} for t, left, total in components]
    return {"ret": "ok", "resp": {"header": {}, "body": {"code": 0, "msg": "ok", "data": data}}}


class _RecordingBus(FakeEventBus):
    def __init__(self) -> None:
        super().__init__()
        self.events: list = []

    def notify(self, event) -> None:
        self.events.append(event)


def _m12_caps():
    register_yeedi_models()
    return dc_hardware._DEVICES["6801mm"].capabilities  # noqa: SLF001


def test_m12_pro_plus_is_known() -> None:
    caps = _m12_caps()
    assert model_name("6801mm") == "yeedi M12 Pro+"
    assert caps.clean.action.command(CleanAction.START).NAME == "clean_V2"
    assert caps.station is not None


def test_m12_pro_plus_asks_only_the_components_it_answers() -> None:
    caps = _m12_caps()
    (get,) = caps.life_span.get
    assert isinstance(get, GetLifeSpanOrEach)
    assert set(get._args) == {
        "brush", "cleaningSolution", "dustBag", "heap", "mopWashingTray",
        "roundMop", "sideBrush", "strainer", "unitCare",
    }
    # The three that made the robot refuse the whole T90 list.
    assert not {"dustBucket", "dustContainerFilter", "heavyDutyCleaningSolution"} & set(get._args)
    assert set(caps.life_span.types) == {LifeSpan(a) for a in get._args}


def test_m12_pro_plus_lifespan_entities() -> None:
    device = FakeDevice(capabilities=_m12_caps())
    sensors = {
        d.key
        for d in sensor.LIFESPAN_ENTITY_DESCRIPTIONS
        if d.component in device.capabilities.life_span.types
    }
    assert sensors == {
        "lifespan_brush", "lifespan_filter", "lifespan_side_brush",
        "lifespan_dust_bag", "lifespan_round_mop",
        "lifespan_cleaning_solution", "lifespan_mop_washing_tray",
        "lifespan_strainer", "lifespan_unit_care",
    }
    buttons = {
        e.entity_description.key
        for e in get_supported_entities(
            [device], button.YeediLifeSpanButton, button.LIFESPAN_DESCRIPTIONS
        )
    }
    assert buttons == {"reset_" + key for key in sensors}


def test_older_models_get_no_new_lifespan_entities() -> None:
    register_yeedi_models()
    vac_max = FakeDevice(capabilities=dc_hardware._DEVICES["04z443"].capabilities)  # noqa: SLF001
    assert {
        e.entity_description.key
        for e in get_supported_entities(
            [vac_max], button.YeediLifeSpanButton, button.LIFESPAN_DESCRIPTIONS
        )
    } == {"reset_lifespan_brush", "reset_lifespan_filter", "reset_lifespan_side_brush"}


def test_refused_list_is_asked_component_by_component() -> None:
    command = GetLifeSpanOrEach([LifeSpan.BRUSH, LifeSpan.DUST_BUCKET, LifeSpan.SIDE_BRUSH])
    result = command._handle_response(FakeEventBus(), REFUSED)
    assert result.state == HandlingState.SUCCESS
    assert [c._args for c in result.requested_commands] == [
        ["brush"], ["dustBucket"], ["sideBrush"],
    ]
    assert all(isinstance(c, GetLifeSpanOrEach) for c in result.requested_commands)


def test_refused_single_component_fails_quietly() -> None:
    result = GetLifeSpanOrEach([LifeSpan.DUST_BUCKET])._handle_response(FakeEventBus(), REFUSED)
    assert result.state == HandlingState.FAILED
    assert not result.requested_commands


def test_accepted_list_is_handled_as_usual() -> None:
    bus = _RecordingBus()
    result = GetLifeSpanOrEach([LifeSpan.BRUSH, LifeSpan.DUST_BAG])._handle_response(
        bus, _answer(("brush", 14798, 18000), ("dustBag", 3000, 3000))
    )
    assert result.state == HandlingState.SUCCESS
    assert not result.requested_commands
    assert {(e.type, e.percent) for e in bus.events if isinstance(e, LifeSpanEvent)} == {
        (LifeSpan.BRUSH, 82.21),
        (LifeSpan.DUST_BAG, 100.0),
    }


def test_t90_based_sheets_use_the_fallback() -> None:
    register_yeedi_models()
    for caps in (
        dc_hardware._DEVICES["4e64gs"].capabilities,  # noqa: SLF001
        experimental_device_info().capabilities,
    ):
        (get,) = caps.life_span.get
        assert isinstance(get, GetLifeSpanOrEach)
        # The full T90 list is kept: the fallback sorts out what the robot knows.
        assert "dustBucket" in get._args


async def test_fallback_runs_through_deebot_client(monkeypatch) -> None:
    """End to end, as the M12 Pro+ answers: list refused, components one by one."""
    known = {"brush": (14798, 18000), "sideBrush": (4403, 9000)}
    sent: list[list[str]] = []

    async def fake_request(self, authenticator, device_info):
        sent.append(list(self._args))
        if len(self._args) > 1 or self._args[0] not in known:
            return REFUSED
        return _answer((self._args[0], *known[self._args[0]]))

    from deebot_client.command import Command

    monkeypatch.setattr(Command, "_execute_api_request", fake_request)
    bus = _RecordingBus()
    command = GetLifeSpanOrEach([LifeSpan.BRUSH, LifeSpan.DUST_BUCKET, LifeSpan.SIDE_BRUSH])
    await command.execute(None, {"class": "6801mm", "did": "x"}, bus)
    assert sent == [["brush", "dustBucket", "sideBrush"], ["brush"], ["dustBucket"], ["sideBrush"]]
    assert {e.type for e in bus.events if isinstance(e, LifeSpanEvent)} == {
        LifeSpan.BRUSH,
        LifeSpan.SIDE_BRUSH,
    }


def test_device_model_comes_from_the_model_table() -> None:
    """The cloud names the M12 Pro+ just "yeedi": the device shows its real name."""
    device = FakeDevice(capabilities=_m12_caps())
    device.device_info = {**device.device_info, "class": "6801mm", "deviceName": "yeedi"}
    (entity,) = get_supported_entities(
        [device],
        button.YeediLifeSpanButton,
        [d for d in button.LIFESPAN_DESCRIPTIONS if d.key == "reset_lifespan_dust_bag"],
    )
    assert _info(entity, "model") == "yeedi M12 Pro+"
    assert _info(entity, "model_id") == "6801mm"
    # An unknown class keeps the cloud name.
    device.device_info = {**device.device_info, "class": "zzzzzz"}
    assert _info(entity, "model") == "yeedi"


def _info(entity, key: str):  # noqa: ANN001, ANN202
    """A field of the entity's device info: a dataclass since Home Assistant 2026.12,
    a dict before (reading it as a dict is deprecated there)."""
    info = entity.device_info
    return info[key] if isinstance(info, dict) else getattr(info, key)


def test_every_lifespan_entity_is_named_in_every_language() -> None:
    """A consumable without its strings would show as an unnamed entity."""
    import json
    from pathlib import Path

    root = Path(sensor.__file__).parent
    files = [root / "strings.json", *sorted((root / "translations").glob("*.json"))]
    assert len(files) == 8
    icons = json.loads((root / "icons.json").read_text(encoding="utf-8"))["entity"]["button"]
    for path in files:
        entity = json.loads(path.read_text(encoding="utf-8"))["entity"]
        for description in sensor.LIFESPAN_ENTITY_DESCRIPTIONS:
            assert entity["sensor"][description.translation_key]["name"], path.name
        for description in button.LIFESPAN_DESCRIPTIONS:
            assert entity["button"][description.translation_key]["name"], path.name
            assert description.translation_key in icons
