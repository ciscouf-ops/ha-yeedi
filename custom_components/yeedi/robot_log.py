"""The last exchanges with each robot, for the diagnostics file.

Testers can download the diagnostics instead of a debug log: what was sent to the
robot, what it answered (codes such as 20003 "not supported" or 20011 "unknown type")
and what it pushed. Map and position traffic, which would flood the list and holds the
plan of the home, is only counted. An exchange repeated as is (the battery asked every
minute while the robot sits on its dock) is kept once with how many times it came, and
the firmware telemetry has a short list of its own: hours on the dock no longer push
out the start the robot refused. Identifiers are redacted with the diagnostics.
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
# Firmware telemetry the robot pushes every few minutes: a short list of its own.
_TELEMETRY_WORDS = ("FwBuryPoint",)
_TELEMETRY_SIZE = 6
# The two lists of robots of the account deebot-client asks for: what they answered.
_DEVICE_LISTS = ("GetDeviceList", "GetGlobalDeviceList")
# What an answer without a device list is kept with: its status, never the account.
_STATUS_KEYS = ("ret", "code", "errno", "error", "msg", "debug")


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


def is_telemetry(name: str) -> bool:
    """Is this firmware telemetry (kept apart from the exchanges)?"""
    return any(word in name for word in _TELEMETRY_WORDS)


def shape(value: Any, depth: int = 0) -> Any:
    """What a value is made of, without its content: the keys, the types, how many.

    Kept for the map answers, which are only counted: it tells which fields a model
    sends (9 room fields on the yeedi cube, an empty list, no data at all) without a
    coordinate, a room name or a piece of the map.
    """
    if isinstance(value, dict):
        if depth >= 3:
            return f"dict[{len(value)}]"
        return {str(k): shape(v, depth + 1) for k, v in list(value.items())[:20]}
    if isinstance(value, list):
        return [len(value), shape(value[0], depth + 1)] if value else [0]
    if isinstance(value, str):
        return f"str[{len(value)}]"
    return type(value).__name__


def _device_list(response: Any, error: BaseException | None) -> dict[str, Any]:
    """What a list of robots of the account answered: how many, which models."""
    entry: dict[str, Any] = {"at": _now()}
    if error is not None:
        entry["error"] = type(error).__name__
        return entry
    if not isinstance(response, dict):
        entry["answer"] = type(response).__name__
        return entry
    devices = response.get("devices")
    if not isinstance(devices, list):
        # deebot-client logs this answer at the info level only ("Failed to get
        # devices"): the reason an account seems empty (issue #12).
        entry["no_device_list"] = True
        entry["keys"] = sorted(str(k) for k in response)
        entry |= {k: _short(response[k]) for k in _STATUS_KEYS if k in response}
        return entry
    robots = [d for d in devices if isinstance(d, dict)]
    entry["robots"] = len(devices)
    entry["classes"] = sorted({str(d.get("class")) for d in robots})
    entry["companies"] = sorted({str(d.get("company")) for d in robots})
    return entry


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The same exchange again: all alike but the time and the repeat count."""
    skip = ("at", "times", "until")
    return {k: v for k, v in a.items() if k not in skip} == {
        k: v for k, v in b.items() if k not in skip
    }


class RobotLog:
    """Ring buffer of the exchanges of each robot (by its did)."""

    def __init__(self) -> None:
        """Initialize."""
        self._entries: dict[str, deque[dict[str, Any]]] = {}
        self._counted: dict[str, dict[str, dict[str, Any]]] = {}
        self._telemetry: dict[str, deque[dict[str, Any]]] = {}
        self._device_lists: dict[str, dict[str, Any]] = {}

    def _add(
        self,
        did: str,
        name: str,
        entry: dict[str, Any],
        code: Any = None,
        data: Any = None,
    ) -> None:
        if is_map(name):
            counts = self._counted.setdefault(did, {}).setdefault(name, {"count": 0})
            counts["count"] += 1
            counts["last"] = entry["at"]
            if code is not None:
                counts["last_code"] = code
            counts["last_shape"] = shape(data)
            return
        if is_telemetry(name):
            self._telemetry.setdefault(did, deque(maxlen=_TELEMETRY_SIZE)).append(entry)
            return
        entries = self._entries.setdefault(did, deque(maxlen=_SIZE))
        if entries and _same(entries[-1], entry):
            # The same exchange again: kept once, with how many times and until when.
            last = entries[-1]
            last["times"] = last.get("times", 1) + 1
            last["until"] = entry["at"]
            return
        entries.append(entry)

    def command(
        self, request: dict[str, Any], response: Any, error: BaseException | None = None
    ) -> None:
        """A command sent through the REST API, with the robot's answer."""
        if (todo := request.get("todo")) in _DEVICE_LISTS:
            self._device_lists[str(todo)] = _device_list(response, error)
            return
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
        data = None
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
                    data = answer["data"]
                    entry["data"] = _short(data)
            elif response.get("ret") != "ok":
                code = response.get("errno")
                entry["errno"] = code
                entry["msg"] = response.get("error") or response.get("debug")
        self._add(str(did), name, entry, code, data)

    def message(self, did: str, name: str, data: Any) -> None:
        """A message the robot pushed (MQTT)."""
        entry: dict[str, Any] = {"at": _now(), "message": name}
        if is_map(name):  # only counted, with the shape of what it held
            self._add(did, name, entry, data=data)
            return
        if data not in (None, {}, ""):
            entry["data"] = _short(data)
        self._add(did, name, entry)

    def device_lists(self) -> dict[str, dict[str, Any]]:
        """What the lists of robots of the account answered, last time."""
        return {todo: dict(entry) for todo, entry in self._device_lists.items()}

    def dump(self, did: str) -> dict[str, Any]:
        """What the diagnostics show for one robot (to be redacted by the caller)."""
        return {
            "last": list(self._entries.get(did, ())),
            "map_and_position_counts": dict(self._counted.get(did, {})),
            "telemetry": list(self._telemetry.get(did, ())),
        }
