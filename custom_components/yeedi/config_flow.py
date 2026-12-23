# Partly derived from the Home Assistant Ecovacs integration
# (https://github.com/home-assistant/core/tree/dev/homeassistant/components/ecovacs),
# Copyright Home Assistant authors, licensed under the Apache License, Version 2.0
# (http://www.apache.org/licenses/LICENSE-2.0). Modified for yeedi accounts.
# This file is distributed as part of ha-yeedi under the GNU GPL v3.0 or later; see NOTICE.
"""Config flow for the Yeedi integration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
import logging
import random
import string
from typing import Any

from aiohttp import ClientError
from deebot_client.api_client import ApiClient
from deebot_client.exceptions import (
    DeviceVerificationRequiredError,
    InvalidAuthenticationError,
    InvalidVerificationCodeError,
    MqttError,
)
from deebot_client.mqtt_client import MqttClient, create_mqtt_config
from deebot_client.util import md5

try:
    import probatio as vol
except ImportError:  # Home Assistant before probatio
    import voluptuous as vol  # type: ignore[no-redef]

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_COUNTRY,
    CONF_DEVICE_ID,
    CONF_PASSWORD,
    CONF_USERNAME,
)
from homeassistant.core import callback
from homeassistant.helpers import aiohttp_client, selector

from .auth import YeediAuthenticator, create_yeedi_rest_config
from .const import (
    CONF_ACCOUNT_CREDENTIALS,
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_SINGLE_MAP,
    CONF_STATION,
    CONF_VERIFY_MQTT_CERTIFICATE,
    DOMAIN,
    LOCAL_PASSWORD,
    LOCAL_USERNAME,
    SELF_HOSTED_KEYS,
)
from .hardware import register_yeedi_models
from .selfhosted import mqtt_kwargs, rest_url

_LOGGER = logging.getLogger(__name__)


def _self_hosted(config: Mapping[str, Any]) -> bool:
    """Does this account use a local server (Bumper) instead of the yeedi cloud?"""
    return bool(rest_url(config) or mqtt_kwargs(config))


def _new_device_id() -> str:
    return "".join(random.choice(string.ascii_uppercase + string.digits) for _ in range(8))


class YeediConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the Yeedi config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> YeediOptionsFlow:
        """Return the options flow."""
        return YeediOptionsFlow()

    _input: dict[str, Any]
    _authenticator: YeediAuthenticator | None = None
    # The login form as filled in, and its step: shown again with a robot error.
    _login_form: tuple[dict[str, Any] | None, str] = (None, "cloud")
    _device_id: str

    async def _async_set_input(self, user_input: dict[str, Any]) -> YeediAuthenticator:
        await self._async_teardown_authenticator()
        self._input = user_input
        self._device_id = user_input.get(CONF_DEVICE_ID) or _new_device_id()
        self._authenticator = YeediAuthenticator(
            create_yeedi_rest_config(
                aiohttp_client.async_get_clientsession(self.hass),
                device_id=self._device_id,
                alpha_2_country=user_input[CONF_COUNTRY],
                override_rest_url=rest_url(user_input),
            ),
            user_input[CONF_USERNAME],
            md5(user_input[CONF_PASSWORD]),
            password_only=rest_url(user_input) is not None,
        )
        return self._authenticator

    async def _async_teardown_authenticator(self) -> None:
        if self._authenticator is not None:
            await self._authenticator.teardown()
            self._authenticator = None

    @callback
    def async_remove(self) -> None:
        """Tear down the authenticator when the flow is removed."""
        super().async_remove()
        if self._authenticator is not None:
            self.hass.async_create_background_task(
                self._async_teardown_authenticator(),
                name="yeedi_config_flow_authenticator_teardown",
            )

    async def _async_validate(self, authenticator: YeediAuthenticator) -> dict[str, str]:
        """Try to log in and to reach the MQTT broker."""
        try:
            await authenticator.authenticate()
        except DeviceVerificationRequiredError:
            raise
        except ValueError:
            # A self-hosted address that is not a valid URL or host name (UnicodeError
            # is a ValueError). On the cloud it is something else: an unexpected error.
            if not rest_url(self._input):
                _LOGGER.exception("Unexpected exception during login")
                return {"base": "unknown"}
            _LOGGER.debug("Invalid self-hosted REST address", exc_info=True)
            return {"base": "invalid_url"}
        except ClientError:
            _LOGGER.debug("Cannot connect", exc_info=True)
            return {"base": "cannot_connect"}
        except InvalidAuthenticationError:
            return {"base": "invalid_auth"}
        except Exception:
            _LOGGER.exception("Unexpected exception during login")
            return {"base": "unknown"}

        try:
            mqtt_config = await self.hass.async_add_executor_job(
                lambda: create_mqtt_config(
                    device_id=self._device_id,
                    country=self._input[CONF_COUNTRY],
                    **mqtt_kwargs(self._input),
                )
            )
        except (ValueError, MqttError):
            # deebot-client raises MqttError for an address without mqtt:// or mqtts://
            # or without a host name, ValueError for one it cannot read at all.
            if not mqtt_kwargs(self._input):
                _LOGGER.exception("Unexpected exception in the MQTT settings")
                return {"base": "unknown"}
            _LOGGER.debug("Invalid self-hosted MQTT address", exc_info=True)
            return {"base": "invalid_url"}
        try:
            await MqttClient(mqtt_config, authenticator).verify_config()
        except MqttError:
            _LOGGER.debug("Cannot connect to MQTT", exc_info=True)
            return {"base": "cannot_connect"}
        except InvalidAuthenticationError:
            return {"base": "invalid_auth"}
        except Exception:
            _LOGGER.exception("Unexpected exception during MQTT check")
            return {"base": "unknown"}
        return await self._async_check_robots(authenticator)

    async def _async_check_robots(self, authenticator: YeediAuthenticator) -> dict[str, str]:
        """Without a robot the integration would be set up empty: say what to do instead.

        A local server lists a robot only once the robot has connected to it. On the
        yeedi cloud, the robot must be in the account (issue #12). Not on
        re-authentication: the robots of the entry are known already.
        """
        if self.source == SOURCE_REAUTH:
            return {}
        local = bool(rest_url(self._input))
        register_yeedi_models()
        try:
            devices = await ApiClient(authenticator).get_devices()
        except Exception:
            if local:
                _LOGGER.debug("Could not list the robots of the local server", exc_info=True)
                return {"base": "cannot_connect"}
            # The account signed in: its robots are listed again at setup, which retries.
            _LOGGER.debug("Could not list the robots of the account", exc_info=True)
            return {}
        if not (devices.mqtt or devices.xmpp or devices.not_supported):
            return {"base": "no_robot" if local else "no_robot_cloud"}
        return {}

    def _finish_flow(self) -> ConfigFlowResult:
        self._input[CONF_DEVICE_ID] = self._device_id
        if self._authenticator is not None and (
            account := self._authenticator.account_credentials
        ):
            self._input[CONF_ACCOUNT_CREDENTIALS] = asdict(account)
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=self._input
            )
        if self.source == SOURCE_RECONFIGURE:
            # The whole data is replaced: going back to the cloud drops the local addresses.
            # The robots are the same ones: what was found about them is kept.
            entry = self._get_reconfigure_entry()
            if CONF_SINGLE_MAP in entry.data:
                self._input[CONF_SINGLE_MAP] = entry.data[CONF_SINGLE_MAP]
            return self.async_update_reload_and_abort(
                entry,
                title=self._input[CONF_USERNAME],
                data=self._input,
            )
        return self.async_create_entry(title=self._input[CONF_USERNAME], data=self._input)

    def _show_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
        step_id: str = "cloud",
    ) -> ConfigFlowResult:
        # Bumper accepts any account: on a local server the account may stay empty.
        account = vol.Optional if step_id == "self_hosted" else vol.Required
        schema: dict[Any, Any] = {
            account(CONF_USERNAME): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
            ),
            account(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Required(CONF_COUNTRY): selector.CountrySelector(),
        }
        if step_id == "self_hosted":
            # Bumper (experimental): only asked for when the user chose a local server.
            schema |= {
                vol.Required(CONF_OVERRIDE_REST_URL): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
                ),
                vol.Required(CONF_OVERRIDE_MQTT_URL): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
                ),
                vol.Optional(
                    CONF_VERIFY_MQTT_CERTIFICATE, default=False
                ): selector.BooleanSelector(),
            }
        if not user_input:
            user_input = self._current_values(step_id)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                data_schema=vol.Schema(schema), suggested_values=user_input
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Cloud or local server, like the Ecovacs integration; most people pick the cloud."""
        if user_input:
            # Direct call with an account (tests, older flows): keep working as before.
            step = "self_hosted" if _self_hosted(user_input) else "cloud"
            return await self._async_login(user_input, step)
        return self.async_show_menu(step_id="user", menu_options=["cloud", "self_hosted"])

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Switch an entry between the yeedi cloud and a local server, keeping its entities."""
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["cloud", "self_hosted"]
        )

    def _current_values(self, step_id: str) -> dict[str, Any]:
        """What the form starts with: the country, and the entry's values when reconfiguring.

        The password is never shown again, and the account of the other mode is not
        carried over (a placeholder Bumper account would make no sense on the cloud).
        """
        values: dict[str, Any] = {CONF_COUNTRY: self.hass.config.country}
        if self.source != SOURCE_RECONFIGURE:
            return values
        data = self._get_reconfigure_entry().data
        values[CONF_COUNTRY] = data.get(CONF_COUNTRY) or values[CONF_COUNTRY]
        if _self_hosted(data) == (step_id == "self_hosted"):
            values[CONF_USERNAME] = data.get(CONF_USERNAME)
        if step_id == "self_hosted":
            values |= {key: data[key] for key in SELF_HOSTED_KEYS if key in data}
        return values

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the yeedi account."""
        return await self._async_login(user_input, "cloud")

    async def async_step_self_hosted(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account and the addresses of a local Bumper server (experimental)."""
        return await self._async_login(user_input, "self_hosted")

    async def _async_login(
        self, user_input: dict[str, Any] | None, step_id: str
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        shown = user_input
        if user_input:
            user_input = dict(user_input)
            if step_id == "self_hosted":
                user_input[CONF_USERNAME] = (
                    user_input.get(CONF_USERNAME) or ""
                ).strip() or LOCAL_USERNAME
                user_input[CONF_PASSWORD] = user_input.get(CONF_PASSWORD) or LOCAL_PASSWORD
            else:
                for key in SELF_HOSTED_KEYS:
                    user_input.pop(key, None)
            if self.source == SOURCE_RECONFIGURE:
                entry = self._get_reconfigure_entry()
                if any(
                    other.data.get(CONF_USERNAME) == user_input[CONF_USERNAME]
                    for other in self._async_current_entries(include_ignore=False)
                    if other.entry_id != entry.entry_id
                ):
                    return self.async_abort(reason="already_configured")
                # Same client id as before: the robot and Home Assistant see the same device.
                if entry.data.get(CONF_DEVICE_ID):
                    user_input.setdefault(CONF_DEVICE_ID, entry.data[CONF_DEVICE_ID])
            elif self.source != SOURCE_REAUTH:
                self._async_abort_entries_match({CONF_USERNAME: user_input[CONF_USERNAME]})
            if getattr(self, "_input", None) and CONF_DEVICE_ID in self._input:
                user_input.setdefault(CONF_DEVICE_ID, self._input[CONF_DEVICE_ID])
            # Shown again if yeedi asks for a code and then the account has no robot.
            self._login_form = (shown, step_id)
            errors = await self._async_try_login(user_input)
            if errors is None:
                return await self.async_step_device_verification()
            if not errors:
                return self._finish_flow()
        # The form comes back as it was filled in, without the placeholder account.
        return self._show_form(shown, errors, step_id)

    async def _async_try_login(self, user_input: dict[str, Any]) -> dict[str, str] | None:
        """Log in; None when yeedi sent a verification code to enter next."""
        authenticator = await self._async_set_input(user_input)
        try:
            return await self._async_validate(authenticator)
        except DeviceVerificationRequiredError:
            try:
                await authenticator.request_device_verification_code()
            except Exception:
                _LOGGER.exception("Cannot request the verification code")
                return {"base": "unknown"}
            return None

    async def async_step_device_verification(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the e-mail verification code Yeedi may ask for."""
        errors: dict[str, str] = {}
        if user_input and self._authenticator is not None:
            try:
                await self._authenticator.verify_device(user_input["verification_code"])
            except InvalidVerificationCodeError:
                errors["verification_code"] = "invalid_verification_code"
            except ClientError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during device verification")
                errors["base"] = "unknown"
            else:
                # Signed in: the robots are checked as without a code.
                if robot_errors := await self._async_check_robots(self._authenticator):
                    shown, step_id = self._login_form
                    return self._show_form(shown, robot_errors, step_id)
                return self._finish_flow()
        return self.async_show_form(
            step_id="device_verification",
            data_schema=vol.Schema({vol.Required("verification_code"): str}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Re-authenticate."""
        self._input = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask only for the password; the country and a self-hosted server are kept."""
        errors: dict[str, str] = {}
        if user_input:
            errors = await self._async_try_login({**self._input, **user_input})
            if errors is None:
                return await self.async_step_device_verification()
            if not errors:
                return self._finish_flow()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    )
                }
            ),
            description_placeholders={"username": self._input[CONF_USERNAME]},
            errors=errors,
        )


class YeediOptionsFlow(OptionsFlow):
    """Options: whether the robot has an auto-empty station."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_STATION,
                        default=self.config_entry.options.get(CONF_STATION, False),
                    ): bool,
                }
            ),
        )
