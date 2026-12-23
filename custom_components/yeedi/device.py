"""The robot, as deebot-client's ``Device``, with what the yeedi integration adds."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from deebot_client.authentication import Authenticator
from deebot_client.device import Device
from deebot_client.message import MessagePayloadType
from deebot_client.models import DeviceInfo

from .commands import notify_clean_job
from .robot_log import RobotLog

_LOGGER = logging.getLogger(__name__)

_CLEAN_INFO_MESSAGES = frozenset({"onCleanInfo", "onCleanInfo_V2"})
# The position the robot pushes as it moves (deebot-client reads it as getPos).
_POSITION_MESSAGES = frozenset({"onPos", "reportPos"})


def _body_data(message: MessagePayloadType) -> Any:
    """The ``body.data`` of a message, as deebot-client receives it."""
    if isinstance(message, (bytes, bytearray, str)):
        message = json.loads(message)
    if not isinstance(message, dict):
        return None
    body = message.get("body", message)
    return body.get("data") if isinstance(body, dict) else None


class YeediDevice(Device):
    """deebot-client's robot, which also reads the job from the clean info it pushes.

    deebot-client turns the clean info into the robot state and drops the rest. The
    job (which rooms, which zone) is what the map card shows while the robot cleans,
    and what tells a paused job apart (see ``CleanJobEvent``).
    """

    def __init__(
        self,
        device_info: DeviceInfo,
        authenticator: Authenticator,
        robot_log: RobotLog | None = None,
    ) -> None:
        """Initialize; ``robot_log`` keeps the pushed messages for the diagnostics."""
        super().__init__(device_info, authenticator)
        self._robot_log = robot_log
        # When the robot last pushed its position (time.monotonic()), if ever.
        self.position_pushed_at: float | None = None

    def _handle_message(
        self, message_name: str, message_data: MessagePayloadType
    ) -> None:
        super()._handle_message(message_name, message_data)
        try:  # what is added here never gets in the way of deebot-client's handling
            self._read_message(message_name, message_data)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Could not read %s for the job and the log", message_name, exc_info=True)

    def _read_message(self, message_name: str, message_data: MessagePayloadType) -> None:
        if message_name.removesuffix("_V2") in _POSITION_MESSAGES:
            # The robot pushes where it is: the map need not ask (see YeediMapData).
            self.position_pushed_at = time.monotonic()
        clean_info = message_name in _CLEAN_INFO_MESSAGES
        if not clean_info and self._robot_log is None:
            return
        try:
            data = _body_data(message_data)
        except ValueError:
            _LOGGER.debug("Unreadable %s: %s", message_name, message_data)
            return
        if self._robot_log is not None:
            self._robot_log.message(str(self.device_info.get("did")), message_name, data)
        if clean_info:
            notify_clean_job(self.events, data)
