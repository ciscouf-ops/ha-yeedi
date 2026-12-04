"""The last exchanges with each robot, for the diagnostics file.

Testers can download the diagnostics instead of a debug log: what was sent to the
robot, what it answered (codes such as 20003 "not supported" or 20011 "unknown type")
and what it pushed. Map and position traffic, which would flood the list and holds the
plan of the home, is only counted. Identifiers are redacted with the diagnostics.
"""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
import json
from typing import Any

_SIZE = 60  # exchanges kept per robot
_TEXT = 500  # characters kept of what was sent or answered
# Names of the map and position commands and messages: counted, never stored.
_MAP_WORDS = ("Map", "Pos", "Trace")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# Account, robot and network identifiers: never in a file people attach to issues.
REDACT_KEYS = frozenset(
    {
        "device_id",
        "did",
        "name",  # robot serial number
        "resource",
        "token",
        "user_id",
        "uid",
        "mac",
        "ip",
        "ssid",
        "homeId",
        "sn",
        "bssid",
        "wifiName",
        "toId",
        "toRes",
    }
)
_REDACTED = "**REDACTED**"


def _redact(value: Any) -> Any:
    """A copy with the identifiers replaced, at any depth."""
    if isinstance(value, dict):
        return {
            k: _REDACTED if k in REDACT_KEYS and v not in (None, "") else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _short(value: Any) -> Any:
    """The value as is when small, else its JSON text cut short.

    The text is redacted here: the diagnostics redact by key, which they cannot do
    inside a text.
    """
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= _TEXT:
        return value
    text = json.dumps(_redact(value), ensure_ascii=False, default=str)
    return text[:_TEXT] + "…"


def is_map(name: str) -> bool:
    """Is this a map or position command or message (counted, not stored)?"""
    return any(word in name for word in _MAP_WORDS)


class RobotLog:
    """Ring buffer of the exchanges of each robot (by its did)."""

    def __init__(self) -> None:
        """Initialize."""
        self._entries: dict[str, deque[dict[str, Any]]] = {}
        self._counted: dict[str, dict[str, dict[str, Any]]] = {}

    def _add(self, did: str, name: str, entry: dict[str, Any], code: Any = None) -> None:
        if is_map(name):
            counts = self._counted.setdefault(did, {}).setdefault(name, {"count": 0})
            counts["count"] += 1
            counts["last"] = entry["at"]
            if code is not None:
                counts["last_code"] = code
            return
        self._entries.setdefault(did, deque(maxlen=_SIZE)).append(entry)

    def command(
        self, request: dict[str, Any], response: Any, error: BaseException | None = None
    ) -> None:
        """A command sent through the REST API, with the robot's answer."""
        did = request.get("toId") or request.get("did")
        name = request.get("cmdName") or request.get("td")
        if not did or not isinstance(name, str):
            return
        payload = request.get("payload")
        body = payload.get("body") if isinstance(payload, dict) else None
        sent = body.get("data") if isinstance(body, dict) and "data" in body else payload
        entry: dict[str, Any] = {"at": _now(), "command": name}
        if sent not in (None, {}, ""):
            entry["sent"] = _short(sent)
        code = None
        if error is not None:
            entry["error"] = type(error).__name__
        elif isinstance(response, dict):
            entry["ret"] = response.get("ret")
            resp = response.get("resp")
            answer = resp.get("body") if isinstance(resp, dict) else None
            if isinstance(answer, dict):
                code = answer.get("code")
                entry["code"] = code
                if answer.get("msg") not in (None, "ok"):
                    entry["msg"] = answer.get("msg")
                if "data" in answer:
                    entry["data"] = _short(answer["data"])
            elif response.get("ret") != "ok":
                code = response.get("errno")
                entry["errno"] = code
                entry["msg"] = response.get("error") or response.get("debug")
        self._add(str(did), name, entry, code)

    def message(self, did: str, name: str, data: Any) -> None:
        """A message the robot pushed (MQTT)."""
        entry: dict[str, Any] = {"at": _now(), "message": name}
        if data not in (None, {}, ""):
            entry["data"] = _short(data)
        self._add(did, name, entry)

    def dump(self, did: str) -> dict[str, Any]:
        """What the diagnostics show for one robot (to be redacted by the caller)."""
        return {
            "last": list(self._entries.get(did, ())),
            "map_and_position_counts": dict(self._counted.get(did, {})),
        }
