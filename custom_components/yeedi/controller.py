# Derived from the Home Assistant Ecovacs integration
# (https://github.com/home-assistant/core/tree/dev/homeassistant/components/ecovacs),
# Copyright Home Assistant authors, licensed under the Apache License, Version 2.0
# (http://www.apache.org/licenses/LICENSE-2.0). Modified for yeedi accounts.
# This file is distributed as part of ha-yeedi under the GNU GPL v3.0 or later; see NOTICE.
"""Controller: one Yeedi account, its robots and the shared MQTT connection."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from functools import partial
import logging
from typing import Any

from deebot_client.api_client import ApiClient
from deebot_client.device import Device
from deebot_client.events import FirmwareEvent, MultimapStateEvent, NetworkInfoEvent
from deebot_client.exceptions import (
    DeebotError,
    DeviceVerificationRequiredError,
    InvalidAuthenticationError,
)
from deebot_client.models import AccountCredentials, DeviceInfo
from deebot_client.mqtt_client import MqttClient, create_mqtt_config
from deebot_client.util import md5

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_COUNTRY,
    CONF_DEVICE_ID,
    CONF_PASSWORD,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import (
    aiohttp_client,
    device_registry as dr,
    issue_registry as ir,
)

from .auth import YeediAuthenticator, create_yeedi_rest_config
from .const import CONF_ACCOUNT_CREDENTIALS, CONF_SINGLE_MAP, DOMAIN
from .device import YeediDevice
from .robot_log import RobotLog
from .selfhosted import mqtt_kwargs, rest_url
from .hardware import experimental_device_info, register_yeedi_models
from .map_data import YeediMapData
from .suction import YeediSuction

_LOGGER = logging.getLogger(__name__)

type YeediConfigEntry = ConfigEntry[YeediController]

ISSUES_URL = "https://github.com/ciscouf-ops/ha-yeedi/issues"


def no_robot_issue_id(entry_id: str) -> str:
    """Repair issue of an account or local server that lists no robot, one per entry.

    The id dates from when only a local server had this issue: kept, so that an
    issue raised before is still found and removed.
    """
    return f"self_hosted_no_robot_{entry_id}"


class YeediController:
    """Yeedi controller."""

    def __init__(self, hass: HomeAssistant, entry: YeediConfigEntry) -> None:
        """Initialize controller."""
        self._hass = hass
        self._entry = entry
        config = entry.data
        self._devices: list[Device] = []
        self.map_data: dict[str, YeediMapData] = {}
        self.suction: dict[str, YeediSuction] = {}
        # What the entities were built from (see ``_reload_key`` in ``__init__``).
        self.reload_key: tuple[Any, ...] | None = None
        self._unsubscribe_device_events: list[Callable[[], None]] = []
        self._device_id = config[CONF_DEVICE_ID]
        self._self_hosted = rest_url(config) is not None
        country = config[CONF_COUNTRY]

        register_yeedi_models()

        # The last exchanges with each robot, for the diagnostics.
        self.robot_log = RobotLog()
        self._authenticator = YeediAuthenticator(
            create_yeedi_rest_config(
                aiohttp_client.async_get_clientsession(hass),
                device_id=self._device_id,
                alpha_2_country=country,
                override_rest_url=rest_url(config),
            ),
            config[CONF_USERNAME],
            md5(config[CONF_PASSWORD]),
            account_credentials=(
                AccountCredentials(**account)
                if (account := config.get(CONF_ACCOUNT_CREDENTIALS))
                else None
            ),
            robot_log=self.robot_log,
            password_only=self._self_hosted,
        )
        self._unsubscribe_account_credentials = (
            self._authenticator.subscribe_account_credentials(
                self._async_store_account_credentials
            )
        )
        self._api_client = ApiClient(self._authenticator)
        self._mqtt_config_fn = partial(
            create_mqtt_config,
            device_id=self._device_id,
            country=country,
            **mqtt_kwargs(config),
        )
        self._mqtt_client: MqttClient | None = None

    async def initialize(self) -> None:
        """Connect to the account and the robots."""
        try:
            devices = await self._api_client.get_devices()
            # A model nobody has reported yet: try it with the recent yeedi base rather
            # than leaving it out, and ask its owner to report it.
            experimental = [
                d for d in devices.not_supported if d.get("company") == "eco-ng"
            ]
            # Settings > Repairs: a model in experimental mode, until it is known.
            for info in devices.mqtt:
                ir.async_delete_issue(
                    self._hass, DOMAIN, f"experimental_model_{info.api.get('class')}"
                )
            for device_config in experimental:
                class_ = str(device_config.get("class"))
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    f"experimental_model_{class_}",
                    is_fixable=False,
                    learn_more_url=ISSUES_URL,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="experimental_model",
                    translation_placeholders={
                        "model": class_,
                        "name": str(
                            device_config.get("nick")
                            or device_config.get("deviceName")
                            or class_
                        ),
                        "url": ISSUES_URL,
                    },
                )
            for device_config in experimental:
                _LOGGER.warning(
                    "Robot %s (class %s) is not known yet: it is set up in experimental"
                    " mode, some entities may stay unavailable. Please open an issue at"
                    " https://github.com/ciscouf-ops/ha-yeedi/issues with its class,"
                    " its model name and the diagnostics.",
                    device_config.get("nick") or device_config.get("name"),
                    device_config.get("class"),
                )
            mqtt_infos = [
                *devices.mqtt,
                *(DeviceInfo(d, experimental_device_info()) for d in experimental),
            ]
            if mqtt_infos:
                mqtt = await self._get_mqtt_client()
                mqtt_devices = [
                    YeediDevice(info, self._authenticator, self.robot_log)
                    for info in mqtt_infos
                ]
                async with asyncio.TaskGroup() as tg:

                    async def _init(device: Device) -> None:
                        # One robot failing must not take the others down.
                        try:
                            await device.initialize(mqtt)
                        except Exception:
                            _LOGGER.exception(
                                "Could not initialize robot %s",
                                device.device_info.get("nick")
                                or device.device_info.get("name"),
                            )
                            return
                        self._subscribe_device_info_events(device)
                        map_data = YeediMapData(self._hass, device)
                        await map_data.async_start()
                        self.map_data[device.device_info["did"]] = map_data
                        suction = YeediSuction(device)
                        suction.start()
                        self.suction[device.device_info["did"]] = suction
                        self._devices.append(device)

                    for device in mqtt_devices:
                        tg.create_task(_init(device))

                if not self._devices:
                    raise ConfigEntryNotReady(
                        translation_domain=DOMAIN, translation_key="setup_error"
                    )

            no_robot = not mqtt_infos and not devices.xmpp and not devices.not_supported
            issue_id = no_robot_issue_id(self._entry.entry_id)
            if no_robot and self._self_hosted:
                _LOGGER.warning(
                    "The local server lists no robot. A robot shows up there once it"
                    " has connected to it: check that its DNS points to the server and"
                    " that it accepts the server's certificates (see the README,"
                    " Self-hosted server). Then reload the integration."
                )
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="self_hosted_no_robot",
                    translation_placeholders={"server": str(rest_url(self._entry.data))},
                )
            elif no_robot:
                # Issue #12: the diagnostics say what the two device lists answered.
                _LOGGER.warning(
                    "No robot found in the yeedi account: check that the robot shows"
                    " in the yeedi app with this account, and that the country of the"
                    " integration is the one chosen in the app"
                )
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    learn_more_url=ISSUES_URL,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="cloud_no_robot",
                    translation_placeholders={
                        "account": self._entry.title,
                        "url": ISSUES_URL,
                    },
                )
            else:
                ir.async_delete_issue(self._hass, DOMAIN, issue_id)

            for device_config in devices.xmpp + [
                d for d in devices.not_supported if d not in experimental
            ]:
                _LOGGER.warning(
                    "Robot %s (class %s) is not supported yet. Please open an issue"
                    " with these details: %s",
                    device_config.get("nick") or device_config.get("name"),
                    device_config.get("class"),
                    {k: v for k, v in device_config.items() if k != "did"},
                )
        except DeviceVerificationRequiredError as ex:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="device_verification_required",
            ) from ex
        except InvalidAuthenticationError as ex:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from ex
        except DeebotError as ex:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="setup_error"
            ) from ex

    async def _async_store_account_credentials(
        self, account: AccountCredentials
    ) -> None:
        self._hass.config_entries.async_update_entry(
            self._entry,
            data={**self._entry.data, CONF_ACCOUNT_CREDENTIALS: asdict(account)},
        )

    def _subscribe_device_info_events(self, device: Device) -> None:
        identifier = (DOMAIN, device.device_info["did"])
        device_registry = dr.async_get(self._hass)

        def device_entry() -> dr.DeviceEntry | None:
            return device_registry.async_get_device_by_identifier(
                identifier, self._entry.entry_id
            )

        async def on_firmware(event: FirmwareEvent) -> None:
            if entry := device_entry():
                device_registry.async_update_device(entry.id, sw_version=event.version)

        async def on_network(event: NetworkInfoEvent) -> None:
            if event.mac and (entry := device_entry()):
                device_registry.async_update_device(
                    entry.id,
                    new_connections={(dr.CONNECTION_NETWORK_MAC, event.mac)},
                )

        self._unsubscribe_device_events.extend(
            (
                device.events.subscribe(FirmwareEvent, on_firmware),
                device.events.subscribe(NetworkInfoEvent, on_network),
            )
        )

    async def teardown(self) -> None:
        """Disconnect everything."""
        self._unsubscribe_account_credentials()
        for unsubscribe in self._unsubscribe_device_events:
            unsubscribe()
        for map_data in self.map_data.values():
            await map_data.async_stop()
        for suction in self.suction.values():
            suction.stop()
        for device in self._devices:
            await device.teardown()
        if self._mqtt_client is not None:
            await self._mqtt_client.disconnect()
        await self._authenticator.teardown()

    async def _get_mqtt_client(self) -> MqttClient:
        if self._mqtt_client is None:
            config = await self._hass.async_add_executor_job(self._mqtt_config_fn)
            mqtt = MqttClient(config, self._authenticator)
            await mqtt.verify_config()
            self._mqtt_client = mqtt
        return self._mqtt_client

    @property
    def devices(self) -> list[Device]:
        """Return the connected robots."""
        return self._devices

    def has_multi_map(self, device: Device) -> bool:
        """Can this robot keep several maps? Its model says so and it never said no."""
        map_caps = device.capabilities.map
        return (
            map_caps is not None
            and map_caps.multi_state is not None
            and device.device_info["did"] not in self._entry.data.get(CONF_SINGLE_MAP, [])
        )

    async def async_detect_single_map(self, delay: float = 60.0) -> None:
        """Find the robots that do not answer ``getMultiMapState`` and remember them.

        The model table cannot know every robot and firmware: a robot that leaves this
        command without an answer while it answers another one right after keeps a
        single map. Its id is stored in the entry, which reloads it without the
        "several maps" switch and the "active map" select. A robot that answers
        nothing at all (off, out of reach) is left as it is and asked at the next start.
        """
        await asyncio.sleep(delay)
        found: list[str] = []
        for device in self._devices:
            if not self.has_multi_map(device):
                continue
            multi_state = device.capabilities.map.multi_state
            if device.events.get_last_event(MultimapStateEvent) is not None:
                continue  # it answered already
            if await device.execute_command(multi_state.get[0]):
                continue
            if await device.execute_command(device.capabilities.battery.get[0]):
                _LOGGER.info(
                    "Robot %s does not answer getMultiMapState: it keeps a single map,"
                    " its multi-map entities are removed",
                    device.device_info.get("nick") or device.device_info.get("name"),
                )
                found.append(device.device_info["did"])
        if found:
            known = self._entry.data.get(CONF_SINGLE_MAP, [])
            self._hass.config_entries.async_update_entry(
                self._entry,
                data={**self._entry.data, CONF_SINGLE_MAP: sorted({*known, *found})},
            )
