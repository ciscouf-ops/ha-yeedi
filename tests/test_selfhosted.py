"""Self-hosted server (Bumper): the addresses reach deebot-client, and the cloud stays the default."""

from __future__ import annotations

import ssl
from unittest.mock import AsyncMock, MagicMock, patch

from deebot_client.mqtt_client import create_mqtt_config
import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_COUNTRY, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.yeedi.config_flow import YeediConfigFlow
from custom_components.yeedi.const import (
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_VERIFY_MQTT_CERTIFICATE,
    DOMAIN,
)
from custom_components.yeedi.selfhosted import mqtt_kwargs, rest_url

SELF_HOSTED = {
    CONF_OVERRIDE_REST_URL: "http://192.168.1.10:8007/",
    CONF_OVERRIDE_MQTT_URL: "mqtts://192.168.1.10:8883",
    CONF_VERIFY_MQTT_CERTIFICATE: False,
}
ACCOUNT = {CONF_USERNAME: "me@example.com", CONF_PASSWORD: "secret12", CONF_COUNTRY: "US"}


def test_cloud_is_the_default() -> None:
    assert rest_url({}) is None
    assert rest_url({CONF_OVERRIDE_REST_URL: "  "}) is None
    assert mqtt_kwargs({}) == {}
    assert mqtt_kwargs({CONF_OVERRIDE_MQTT_URL: ""}) == {}


def test_rest_url_is_cleaned() -> None:
    assert rest_url(SELF_HOSTED) == "http://192.168.1.10:8007"


def test_mqtt_without_certificate_check() -> None:
    config = create_mqtt_config(device_id="ABCD1234", country="US", **mqtt_kwargs(SELF_HOSTED))
    assert (config.hostname, config.port) == ("192.168.1.10", 8883)
    assert config.ssl_context is not None
    assert config.ssl_context.verify_mode == ssl.CERT_NONE


def test_mqtt_keeps_the_certificate_check_by_default() -> None:
    kwargs = mqtt_kwargs({CONF_OVERRIDE_MQTT_URL: "mqtts://bumper.lan:8883"})
    assert kwargs == {"override_mqtt_url": "mqtts://bumper.lan:8883"}


def _authenticator() -> MagicMock:
    auth = MagicMock()
    auth.authenticate = AsyncMock()
    auth.teardown = AsyncMock()
    auth.account_credentials = None
    return auth


async def _run_flow(hass: HomeAssistant, user_input: dict):
    """Run the user step directly (the flow manager would also load the frontend)."""
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_USER}
    return await flow.async_step_user(dict(user_input))


async def test_flow_passes_the_self_hosted_addresses(hass: HomeAssistant) -> None:
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config") as rest_config,
        patch("custom_components.yeedi.config_flow.create_mqtt_config") as mqtt_config,
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
    ):
        result = await _run_flow(hass, {**ACCOUNT, **SELF_HOSTED})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert rest_config.call_args.kwargs["override_rest_url"] == "http://192.168.1.10:8007"
    assert mqtt_config.call_args.kwargs["override_mqtt_url"] == "mqtts://192.168.1.10:8883"
    assert mqtt_config.call_args.kwargs["ssl_context"].verify_mode == ssl.CERT_NONE
    assert result["data"][CONF_OVERRIDE_REST_URL] == "http://192.168.1.10:8007/"


async def test_flow_without_addresses_uses_the_cloud(hass: HomeAssistant) -> None:
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config") as rest_config,
        patch("custom_components.yeedi.config_flow.create_mqtt_config") as mqtt_config,
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
    ):
        result = await _run_flow(hass, ACCOUNT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert rest_config.call_args.kwargs["override_rest_url"] is None
    assert "override_mqtt_url" not in mqtt_config.call_args.kwargs


@pytest.mark.parametrize("where", ["rest", "mqtt"])
async def test_flow_reports_an_invalid_address(hass: HomeAssistant, where: str) -> None:
    auth = _authenticator()
    if where == "rest":
        auth.authenticate.side_effect = UnicodeError("label empty")
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=auth),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config"),
        patch(
            "custom_components.yeedi.config_flow.create_mqtt_config",
            side_effect=ValueError("bad URL") if where == "mqtt" else None,
        ),
        patch("custom_components.yeedi.config_flow.MqttClient"),
    ):
        result = await _run_flow(hass, {**ACCOUNT, **SELF_HOSTED})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_url"}
