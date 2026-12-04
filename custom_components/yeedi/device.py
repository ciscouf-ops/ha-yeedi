"""The robot, as deebot-client's ``Device``, with what the yeedi integration adds."""

from __future__ import annotations

import json
import logging
from typing import Any

from deebot_client.device import Device
from deebot_client.message import MessagePayloadType

from .commands import notify_clean_job

_LOGGER = logging.getLogger(__name__)

_CLEAN_INFO_MESSAGES = frozenset({"onCleanInfo", "onCleanInfo_V2"})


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

    def _handle_message(
        self, message_name: str, message_data: MessagePayloadType
    ) -> None:
        super()._handle_message(message_name, message_data)
        if message_name in _CLEAN_INFO_MESSAGES:
            try:
                data = _body_data(message_data)
            except ValueError:
                _LOGGER.debug("Unreadable %s: %s", message_name, message_data)
                return
            notify_clean_job(self.events, data)
