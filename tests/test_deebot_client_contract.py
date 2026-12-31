"""What ha-yeedi uses of deebot-client beyond its public API.

ha-yeedi extends private parts of deebot-client (its model table, its message table,
methods of its commands). A new deebot-client that renames or drops one of them would
not fail loudly: an override that is never called, a model that is never found. This
test names each of them, so that the weekly CI run says exactly what moved.
"""

from __future__ import annotations

import importlib

from deebot_client.authentication import _AuthClient  # noqa: PLC2701
from deebot_client.hardware import get_static_device_info
from deebot_client.messages import get_message
import pytest

from custom_components.yeedi.auth import YeediAuthClient
from custom_components.yeedi.commands import (
    GetMapTraceOrInfo,
    OnYeediMapInfoV2,
    PushedLifeSpan,
    PushedMapSubSet,
    PushedMinorMap,
    YeediReportStats,
)
from custom_components.yeedi.hardware import (
    YEEDI_MODELS,
    register_yeedi_models,
    yeedi_950_capabilities,
)

# (module, dotted attribute) pairs, in the order ha-yeedi's files use them.
USED = [
    # auth.py: the yeedi login replaces three methods and calls four others.
    ("deebot_client.authentication", "_AuthClient._AuthClient__call_private_api"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__call_auth_api"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__call_login_by_it_token"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__do_auth_response"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__sign"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__request_metadata"),
    ("deebot_client.authentication", "_AuthClient._AuthClient__expect_dict"),
    ("deebot_client.authentication", "_AuthClient.post"),
    ("deebot_client.authentication", "_PRIVATE_API_PATH_FORMAT"),
    ("deebot_client.authentication", "_GLOBAL_AUTHCODE_PATH"),
    ("deebot_client.authentication", "_LOGGER"),
    ("deebot_client.authentication", "Authenticator._set_account_credentials"),
    # hardware.py: the yeedi sheets go into deebot-client's model table.
    ("deebot_client.hardware", "_DEVICES"),
    ("deebot_client.hardware", "_NOT_FOUND"),
    ("deebot_client.hardware.cgkjbx", "get_device_info"),
    ("deebot_client.messages.json", "MESSAGES"),
    # commands.py: commands and messages extended through private methods.
    ("deebot_client.command", "Command._execute"),
    ("deebot_client.commands.json.clean", "Clean._execute"),
    ("deebot_client.commands.json.clean", "Clean._get_args"),
    ("deebot_client.commands.json.clean", "CleanV2._get_args"),
    ("deebot_client.commands.json.clean", "CleanAreaV2._get_args"),
    ("deebot_client.commands.json.map", "GetMapSetV2._handle_rooms_subsets"),
    ("deebot_client.commands.json.map", "GetMapSubSet._ROOM_NUM_TO_NAME"),
    ("deebot_client.commands.json.map", "GetMapTrace._handle_body_data_dict"),
    ("deebot_client.commands.json.map", "GetMinorMap._handle_body"),
    ("deebot_client.commands.json.map", "GetMapSubSet._handle_body"),
    ("deebot_client.messages.json.map", "OnMapInfoV2._handle_body_data_dict"),
    ("deebot_client.messages.json.stats", "ReportStats._handle_body_data_dict"),
    ("deebot_client.rs.util", "decompress_base64_data"),
    ("deebot_client.rs.map", "RotationAngle.from_int"),
    # device.py: the job and the log read every message the robot pushes.
    ("deebot_client.device", "Device._handle_message"),
]


@pytest.mark.parametrize(("module", "attribute"), USED, ids=[a for _, a in USED])
def test_deebot_client_still_has_it(module: str, attribute: str) -> None:
    value = importlib.import_module(module)
    for part in attribute.split("."):
        assert hasattr(value, part), f"deebot-client no longer has {module}.{attribute}"
        value = getattr(value, part)


def test_the_overrides_replace_methods_deebot_client_calls() -> None:
    """The three yeedi login methods override methods deebot-client really has."""
    for name in (
        "_AuthClient__call_private_api",
        "_AuthClient__call_auth_api",
        "_AuthClient__call_login_by_it_token",
    ):
        assert getattr(YeediAuthClient, name) is not getattr(_AuthClient, name), name
        assert name in vars(YeediAuthClient), name


def test_yeedi_messages_are_found_by_deebot_client() -> None:
    """deebot-client finds the yeedi readers for what the robots push."""
    register_yeedi_models()
    static = yeedi_950_capabilities()
    assert get_message("onMapInfo_V2", static) is OnYeediMapInfoV2
    # onMapTrace_V2 loses its _V2 on the way, then meets the yeedi reader.
    assert get_message("onMapTrace_V2", static) is GetMapTraceOrInfo
    # What the vac station pushes at the end of a cleaning (#16): without these
    # entries, the map messages would go to deebot-client's commands, and the report
    # to its own reader.
    assert get_message("reportStats", static) is YeediReportStats
    # Under every name a robot can push them with.
    for name, reader in (
        ("MinorMap", PushedMinorMap),
        ("MapSubSet", PushedMapSubSet),
        ("LifeSpan", PushedLifeSpan),
    ):
        for prefix in ("get", "on", "report"):
            for pushed in (f"{prefix}{name}", f"{prefix}{name}_V2"):
                assert get_message(pushed, static) is reader, pushed


async def test_yeedi_models_are_found_by_deebot_client() -> None:
    """A yeedi class gets the yeedi sheet from deebot-client's lookup."""
    register_yeedi_models()
    for model in YEEDI_MODELS:
        assert await get_static_device_info(model) is not None, model
