"""Self-hosted server (Bumper): the addresses reach deebot-client, and the cloud stays the default."""

from __future__ import annotations

import ssl
import time
from unittest.mock import AsyncMock, MagicMock, patch


from deebot_client.api_client import Devices
from deebot_client.models import AccountCredentials, Credentials
from deebot_client.mqtt_client import create_mqtt_config
import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_COUNTRY, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.yeedi.auth import YeediAuthenticator
from custom_components.yeedi.config_flow import YeediConfigFlow
from custom_components.yeedi.const import (
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_VERIFY_MQTT_CERTIFICATE,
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


ROBOT = {"did": "d1", "class": "04z443", "resource": "r", "name": "SN", "nick": "yeedi", "company": "eco-ng"}


def _robots(*listed: dict) -> AsyncMock:
    """ApiClient.get_devices answering the robots a local server lists."""
    return AsyncMock(return_value=Devices([], [], list(listed)))


async def test_flow_passes_the_self_hosted_addresses(hass: HomeAssistant) -> None:
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()) as authenticator,
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config") as rest_config,
        patch("custom_components.yeedi.config_flow.create_mqtt_config") as mqtt_config,
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
        patch("custom_components.yeedi.config_flow.ApiClient.get_devices", _robots(ROBOT)),
    ):
        result = await _run_flow(hass, {**ACCOUNT, **SELF_HOSTED})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert authenticator.call_args.kwargs["password_only"] is True
    assert rest_config.call_args.kwargs["override_rest_url"] == "http://192.168.1.10:8007"
    assert mqtt_config.call_args.kwargs["override_mqtt_url"] == "mqtts://192.168.1.10:8883"
    assert mqtt_config.call_args.kwargs["ssl_context"].verify_mode == ssl.CERT_NONE
    assert result["data"][CONF_OVERRIDE_REST_URL] == "http://192.168.1.10:8007/"


async def test_flow_without_addresses_uses_the_cloud(hass: HomeAssistant) -> None:
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()) as authenticator,
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config") as rest_config,
        patch("custom_components.yeedi.config_flow.create_mqtt_config") as mqtt_config,
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
        patch("custom_components.yeedi.config_flow.ApiClient.get_devices", _robots(ROBOT)),
    ):
        result = await _run_flow(hass, ACCOUNT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert authenticator.call_args.kwargs["password_only"] is False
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


async def test_flow_starts_with_cloud_or_local_server(hass: HomeAssistant) -> None:
    """Most people never see the Bumper fields: they are on their own step."""
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_USER}
    menu = await flow.async_step_user()
    assert menu["type"] is FlowResultType.MENU
    assert menu["menu_options"] == ["cloud", "self_hosted"]
    cloud = await flow.async_step_cloud()
    assert CONF_OVERRIDE_REST_URL not in cloud["data_schema"].schema
    local = await flow.async_step_self_hosted()
    assert CONF_OVERRIDE_REST_URL in local["data_schema"].schema
    assert CONF_OVERRIDE_MQTT_URL in local["data_schema"].schema


async def test_reauth_asks_only_the_password_and_keeps_the_server(hass: HomeAssistant) -> None:
    entry_data = {**ACCOUNT, **SELF_HOSTED, "device_id": "ABCD1234"}
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_REAUTH}
    form = await flow.async_step_reauth(entry_data)
    assert form["step_id"] == "reauth_confirm"
    assert list(form["data_schema"].schema) == [CONF_PASSWORD]

    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config") as rest_config,
        patch("custom_components.yeedi.config_flow.create_mqtt_config") as mqtt_config,
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
        patch.object(flow, "_finish_flow", return_value={"type": "done"}) as finish,
    ):
        await flow.async_step_reauth_confirm({CONF_PASSWORD: "newpass1"})

    finish.assert_called_once()
    assert rest_config.call_args.kwargs["override_rest_url"] == "http://192.168.1.10:8007"
    assert mqtt_config.call_args.kwargs["override_mqtt_url"] == "mqtts://192.168.1.10:8883"
    assert flow._input[CONF_PASSWORD] == "newpass1"
    assert flow._input["device_id"] == "ABCD1234"


async def test_cloud_login_error_is_not_called_an_invalid_address(hass: HomeAssistant) -> None:
    """An unreadable cloud reply (a ValueError) is an unexpected error, not invalid_url."""
    auth = _authenticator()
    auth.authenticate.side_effect = ValueError("Expecting value")
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=auth),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config"),
    ):
        result = await _run_flow(hass, ACCOUNT)
    assert result["errors"] == {"base": "unknown"}


@pytest.mark.parametrize(
    "mqtt_url", ["192.168.1.10:8883", "http://192.168.1.10:8883", "mqtts://:8883"]
)
async def test_flow_reports_an_mqtt_address_deebot_client_refuses(
    hass: HomeAssistant, mqtt_url: str
) -> None:
    """deebot-client raises MqttError (not ValueError) for a wrong scheme or no host."""
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config"),
        patch("custom_components.yeedi.config_flow.MqttClient"),
    ):
        result = await _run_flow(
            hass, {**ACCOUNT, **SELF_HOSTED, CONF_OVERRIDE_MQTT_URL: mqtt_url}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_url"}


def test_plain_mqtt_gets_no_tls() -> None:
    """mqtt:// (Bumper's port 1883) stays plain, whatever the certificate option."""
    kwargs = mqtt_kwargs({CONF_OVERRIDE_MQTT_URL: "mqtt://192.168.1.10", CONF_VERIFY_MQTT_CERTIFICATE: False})
    assert "ssl_context" not in kwargs
    config = create_mqtt_config(device_id="ABCD1234", country="FR", **kwargs)
    assert (config.port, config.ssl_context) == (1883, None)


@pytest.mark.parametrize(("listed", "error"), [((), "no_robot"), ((ROBOT,), None)])
async def test_local_server_must_list_a_robot(hass: HomeAssistant, listed, error) -> None:
    """Without a robot on the server the integration would be set up empty."""
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    with (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config"),
        patch("custom_components.yeedi.config_flow.create_mqtt_config"),
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
        patch("custom_components.yeedi.config_flow.ApiClient.get_devices", _robots(*listed)),
    ):
        result = await _run_flow(hass, {**ACCOUNT, **SELF_HOSTED})
    if error:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": error}
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cloud_account_must_list_a_robot(hass: HomeAssistant) -> None:
    """Issue #12: signed in, but the account lists no robot. Said at once, in the form."""
    m = _flow_mocks(_robots())
    with m[0], m[1], m[2], m[3], m[4]:
        result = await _run_flow(hass, ACCOUNT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "cloud"
    assert result["errors"] == {"base": "no_robot_cloud"}


async def test_cloud_robots_that_cannot_be_listed_do_not_stop_the_flow(hass: HomeAssistant) -> None:
    """The account signed in: the robots are listed again at setup, which retries."""
    m = _flow_mocks(AsyncMock(side_effect=TimeoutError()))
    with m[0], m[1], m[2], m[3], m[4]:
        result = await _run_flow(hass, ACCOUNT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cloud_account_without_robot_after_the_verification_code(hass: HomeAssistant) -> None:
    """yeedi asked for a code, then the account lists no robot: back to the form."""
    from deebot_client.exceptions import DeviceVerificationRequiredError

    auth = _authenticator()
    auth.authenticate.side_effect = [DeviceVerificationRequiredError(), None]
    auth.request_device_verification_code = AsyncMock()
    auth.verify_device = AsyncMock()
    m = _flow_mocks(_robots())
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_USER}
    with patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=auth), m[1], m[2], m[3], m[4]:
        form = await flow.async_step_cloud(dict(ACCOUNT))
        assert form["step_id"] == "device_verification"
        result = await flow.async_step_device_verification({"verification_code": "123456"})
    assert result["step_id"] == "cloud"
    assert result["errors"] == {"base": "no_robot_cloud"}


def _flow_mocks(get_devices=None):
    mqtt = MagicMock()
    mqtt.return_value.verify_config = AsyncMock()
    return (
        patch("custom_components.yeedi.config_flow.YeediAuthenticator", return_value=_authenticator()),
        patch("custom_components.yeedi.config_flow.create_yeedi_rest_config"),
        patch("custom_components.yeedi.config_flow.create_mqtt_config"),
        patch("custom_components.yeedi.config_flow.MqttClient", mqtt),
        patch(
            "custom_components.yeedi.config_flow.ApiClient.get_devices",
            get_devices or _robots(ROBOT),
        ),
    )


async def test_local_server_account_may_stay_empty(hass: HomeAssistant) -> None:
    """Bumper accepts any account: the form no longer requires one."""
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_USER}
    form = await flow.async_step_self_hosted()
    required = {str(key) for key in form["data_schema"].schema if isinstance(key, vol_required())}
    assert CONF_USERNAME not in required and CONF_PASSWORD not in required

    m = _flow_mocks()
    with m[0], m[1], m[2], m[3], m[4]:
        result = await flow.async_step_self_hosted({CONF_COUNTRY: "FR", **SELF_HOSTED})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_USERNAME] == "bumper@local.lan"
    assert len(result["data"][CONF_PASSWORD]) >= 6


def vol_required():
    from custom_components.yeedi.config_flow import vol

    return vol.Required


async def _reconfigure(hass: HomeAssistant, data: dict, choice: str, user_input: dict):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.yeedi.const import DOMAIN

    entry = MockConfigEntry(domain=DOMAIN, title=data[CONF_USERNAME], data=data)
    entry.add_to_hass(hass)
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.context = {"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    menu = await flow.async_step_reconfigure()
    assert menu["type"] is FlowResultType.MENU
    assert menu["menu_options"] == ["cloud", "self_hosted"]
    form = await getattr(flow, f"async_step_{choice}")()
    m = _flow_mocks()
    with m[0], m[1], m[2], m[3], m[4], patch.object(
        hass.config_entries, "async_schedule_reload"
    ):
        result = await getattr(flow, f"async_step_{choice}")(user_input)
    return entry, form, result


async def test_reconfigure_cloud_to_local_keeps_the_entry(hass: HomeAssistant) -> None:
    entry, form, result = await _reconfigure(
        hass, {**ACCOUNT, "device_id": "ABCD1234"}, "self_hosted", {CONF_COUNTRY: "US", **SELF_HOSTED}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_OVERRIDE_REST_URL] == SELF_HOSTED[CONF_OVERRIDE_REST_URL]
    assert entry.data["device_id"] == "ABCD1234"
    assert entry.data[CONF_USERNAME] == "bumper@local.lan"
    assert entry.title == "bumper@local.lan"


async def test_reconfigure_local_to_cloud_drops_the_addresses(hass: HomeAssistant) -> None:
    local = {CONF_USERNAME: "bumper@local.lan", CONF_PASSWORD: "bumper", CONF_COUNTRY: "FR", **SELF_HOSTED, "device_id": "ABCD1234"}
    entry, form, result = await _reconfigure(hass, local, "cloud", ACCOUNT)
    # The placeholder Bumper account is not offered for the cloud.
    suggested = {
        str(key): (key.description or {}).get("suggested_value") for key in form["data_schema"].schema
    }
    assert suggested[CONF_USERNAME] is None
    assert suggested[CONF_PASSWORD] is None
    assert suggested[CONF_COUNTRY] == "FR"
    assert result["reason"] == "reconfigure_successful"
    for key in (CONF_OVERRIDE_REST_URL, CONF_OVERRIDE_MQTT_URL, CONF_VERIFY_MQTT_CERTIFICATE):
        assert key not in entry.data
    assert entry.data[CONF_USERNAME] == ACCOUNT[CONF_USERNAME]
    assert entry.data["device_id"] == "ABCD1234"


async def test_reconfigure_shows_the_current_local_server(hass: HomeAssistant) -> None:
    local = {CONF_USERNAME: "bumper@local.lan", CONF_PASSWORD: "bumper", CONF_COUNTRY: "FR", **SELF_HOSTED}
    _entry, form, _result = await _reconfigure(hass, local, "self_hosted", {CONF_COUNTRY: "FR", **SELF_HOSTED})
    suggested = {
        str(key): (key.description or {}).get("suggested_value") for key in form["data_schema"].schema
    }
    assert suggested[CONF_OVERRIDE_REST_URL] == SELF_HOSTED[CONF_OVERRIDE_REST_URL]
    assert suggested[CONF_USERNAME] == "bumper@local.lan"
    assert suggested[CONF_PASSWORD] is None


async def test_reconfigure_keeps_what_was_found_about_the_robots(hass: HomeAssistant) -> None:
    """The robots found to keep a single map are the same ones after the switch."""
    from custom_components.yeedi.const import CONF_SINGLE_MAP

    entry, _form, result = await _reconfigure(
        hass,
        {**ACCOUNT, "device_id": "ABCD1234", CONF_SINGLE_MAP: ["d1"]},
        "self_hosted",
        {CONF_COUNTRY: "US", **SELF_HOSTED},
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_SINGLE_MAP] == ["d1"]


async def test_form_comes_back_without_the_placeholder_account(hass: HomeAssistant) -> None:
    """After an error the local server form shows what was typed, not "bumper@local.lan"."""
    flow = YeediConfigFlow()
    flow.hass = hass
    flow.context = {"source": config_entries.SOURCE_USER}
    m = _flow_mocks(_robots())
    with m[0], m[1], m[2], m[3], m[4]:
        result = await flow.async_step_self_hosted({CONF_COUNTRY: "FR", **SELF_HOSTED})
    assert result["errors"] == {"base": "no_robot"}
    suggested = {
        str(key): (key.description or {}).get("suggested_value") for key in result["data_schema"].schema
    }
    assert suggested[CONF_USERNAME] is None and suggested[CONF_PASSWORD] is None
    assert suggested[CONF_OVERRIDE_REST_URL] == SELF_HOSTED[CONF_OVERRIDE_REST_URL]


def _credentials() -> Credentials:
    return Credentials(token="t", user_id="u", expires_at=int(time.time()) + 3600)


async def test_local_server_logs_in_with_the_password_only() -> None:
    """Bumper refuses the renewal from the account credentials: it is not tried, nor kept."""
    stored = AccountCredentials(access_token="old", user_id="u")
    auth = YeediAuthenticator(MagicMock(), "me", "hash", account_credentials=stored, password_only=True)
    assert auth.account_credentials is None
    kept = AsyncMock()
    auth.subscribe_account_credentials(kept)
    auth._set_account_credentials(AccountCredentials(access_token="new", user_id="u"))
    assert auth.account_credentials is None
    credentials = _credentials()
    auth._auth_client.login = AsyncMock(return_value=credentials)
    auth._auth_client.login_with_account = AsyncMock()
    assert await auth.authenticate() is credentials
    auth._auth_client.login.assert_awaited_once()
    auth._auth_client.login_with_account.assert_not_awaited()
    await auth.teardown()
    kept.assert_not_called()


async def test_cloud_still_renews_from_the_account_credentials() -> None:
    stored = AccountCredentials(access_token="old", user_id="u")
    auth = YeediAuthenticator(MagicMock(), "me", "hash", account_credentials=stored)
    assert auth.account_credentials == stored
    credentials = _credentials()
    auth._auth_client.login = AsyncMock()
    auth._auth_client.login_with_account = AsyncMock(return_value=credentials)
    assert await auth.authenticate() is credentials
    auth._auth_client.login_with_account.assert_awaited_once_with(stored)
    auth._auth_client.login.assert_not_awaited()
    fresh = AccountCredentials(access_token="new", user_id="u")
    auth._set_account_credentials(fresh)
    assert auth.account_credentials == fresh
    await auth.teardown()
