"""Settings > Repairs: unknown models and a local server without robots."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from deebot_client.api_client import Devices
from deebot_client.models import DeviceInfo
from homeassistant.const import CONF_COUNTRY, CONF_DEVICE_ID, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.yeedi.const import CONF_OVERRIDE_MQTT_URL, CONF_OVERRIDE_REST_URL, DOMAIN
from custom_components.yeedi.controller import YeediController, no_robot_issue_id
from custom_components.yeedi.hardware import yeedi_950_capabilities

ACCOUNT = {
    CONF_USERNAME: "me@example.com",
    CONF_PASSWORD: "secret",
    CONF_COUNTRY: "FR",
    CONF_DEVICE_ID: "ABCD1234",
}
LOCAL = {
    CONF_OVERRIDE_REST_URL: "http://192.168.1.10:8007",
    CONF_OVERRIDE_MQTT_URL: "mqtt://192.168.1.10",
}


async def _initialize(hass: HomeAssistant, data: dict, devices: Devices) -> YeediController:
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    controller = YeediController(hass, entry)
    with (
        patch("custom_components.yeedi.controller.ApiClient.get_devices", AsyncMock(return_value=devices)),
        patch.object(YeediController, "_get_mqtt_client", AsyncMock(return_value=MagicMock())),
        patch("custom_components.yeedi.controller.YeediDevice.initialize", AsyncMock()),
    ):
        await controller.initialize()
    return controller


async def test_local_server_without_robot(hass: HomeAssistant) -> None:
    controller = await _initialize(hass, {**ACCOUNT, **LOCAL}, Devices([], [], []))
    # A local server is logged in with the password only (see YeediAuthenticator).
    assert controller._authenticator._password_only is True
    issue_id = no_robot_issue_id(controller._entry.entry_id)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "self_hosted_no_robot"
    assert issue.translation_placeholders == {"server": "http://192.168.1.10:8007"}
    # Once the robot is there, the issue goes away.
    api = {"did": "d1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    found = Devices([DeviceInfo(api, yeedi_950_capabilities())], [], [])
    map_data = MagicMock()
    map_data.return_value.async_start = AsyncMock()
    map_data.return_value.async_stop = AsyncMock()
    with (
        patch("custom_components.yeedi.controller.ApiClient.get_devices", AsyncMock(return_value=found)),
        patch.object(YeediController, "_get_mqtt_client", AsyncMock(return_value=MagicMock())),
        patch("custom_components.yeedi.controller.YeediDevice.initialize", AsyncMock()),
        patch("custom_components.yeedi.controller.YeediDevice.teardown", AsyncMock()),
        patch("custom_components.yeedi.controller.YeediMapData", map_data),
        patch("custom_components.yeedi.controller.YeediSuction"),
        patch.object(YeediController, "_subscribe_device_info_events"),
        # The new robot asks for its state at once: nothing leaves the test.
        patch("deebot_client.command.Command.execute", AsyncMock()),
    ):
        await controller.initialize()
        await controller.teardown()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_cloud_account_without_robot(hass: HomeAssistant) -> None:
    """Issue #12: the entry loaded with no robot and only a log line said why."""
    controller = await _initialize(hass, ACCOUNT, Devices([], [], []))
    assert controller._authenticator._password_only is False
    issue_id = no_robot_issue_id(controller._entry.entry_id)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "cloud_no_robot"
    assert set(issue.translation_placeholders) == {"account", "url"}
    # The robot shows up: the issue goes away.
    api = {"did": "d1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}
    found = Devices([DeviceInfo(api, yeedi_950_capabilities())], [], [])
    map_data = MagicMock()
    map_data.return_value.async_start = AsyncMock()
    map_data.return_value.async_stop = AsyncMock()
    with (
        patch("custom_components.yeedi.controller.ApiClient.get_devices", AsyncMock(return_value=found)),
        patch.object(YeediController, "_get_mqtt_client", AsyncMock(return_value=MagicMock())),
        patch("custom_components.yeedi.controller.YeediDevice.initialize", AsyncMock()),
        patch("custom_components.yeedi.controller.YeediDevice.teardown", AsyncMock()),
        patch("custom_components.yeedi.controller.YeediMapData", map_data),
        patch("custom_components.yeedi.controller.YeediSuction"),
        patch.object(YeediController, "_subscribe_device_info_events"),
        patch("deebot_client.command.Command.execute", AsyncMock()),
    ):
        await controller.initialize()
        await controller.teardown()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


def test_every_issue_has_its_text() -> None:
    """The translation keys raised in the code exist in every language."""
    import json
    from pathlib import Path

    folder = Path(__file__).parent.parent / "custom_components" / "yeedi"
    for path in [folder / "strings.json", *sorted((folder / "translations").glob("*.json"))]:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("experimental_model", "self_hosted_no_robot", "cloud_no_robot", "consumable_low"):
            assert {"title", "description"} <= set(data["issues"][key]), (path.name, key)
        assert "no_robot_cloud" in data["config"]["error"], path.name
        assert "rooms_on_other_map" in data["exceptions"], path.name


async def test_unknown_model_is_a_repair_until_it_is_known(hass: HomeAssistant) -> None:
    unknown = {"did": "d2", "class": "zz9zz9", "resource": "r", "name": "SN2", "nick": "Robbie", "company": "eco-ng"}
    controller = await _initialize(hass, ACCOUNT, Devices([], [], [unknown]))
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "experimental_model_zz9zz9")
    assert issue is not None
    assert issue.translation_placeholders["name"] == "Robbie"
    assert issue.learn_more_url.endswith("/issues")
    await controller.teardown()


async def test_worn_consumable_notice(hass: HomeAssistant) -> None:
    """A consumable at 5 % or less shows in Settings > Repairs, until it is reset."""
    from deebot_client import hardware as dc_hardware
    from deebot_client.events import LifeSpan, LifeSpanEvent

    from custom_components.yeedi import sensor
    from custom_components.yeedi.hardware import register_yeedi_models

    from .conftest import FakeDevice
    from .test_platforms import _ready

    register_yeedi_models()
    device = FakeDevice(capabilities=dc_hardware._DEVICES["04z443"].capabilities)  # noqa: SLF001
    caps = device.capabilities.life_span
    entity = next(
        sensor.YeediLifespanSensor(device, caps, d)
        for d in sensor.LIFESPAN_ENTITY_DESCRIPTIONS
        if d.component is LifeSpan.FILTER
    )
    _ready(entity)
    entity.hass = hass
    await entity.async_added_to_hass()
    issues = ir.async_get(hass)
    issue_id = "consumable_did123_filter"

    await device.events.emit(LifeSpanEvent(LifeSpan.FILTER, 40.0, 3600))
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    await device.events.emit(LifeSpanEvent(LifeSpan.BRUSH, 2.0, 60))  # another part
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    await device.events.emit(LifeSpanEvent(LifeSpan.FILTER, 4.4, 300))
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.translation_key == "consumable_low"
    assert issue.translation_placeholders["percent"] == "4"
    assert issue.translation_placeholders["robot"] == "yeedi"
    await device.events.emit(LifeSpanEvent(LifeSpan.FILTER, 100.0, 9000))  # reset
    assert issues.async_get_issue(DOMAIN, issue_id) is None
