"""Self-hosted (Bumper) support: point the integration at a local server instead of the cloud.

Same option names as Home Assistant's Ecovacs integration: ``override_rest_url``,
``override_mqtt_url`` and ``verify_mqtt_certificate``. Empty means the yeedi cloud.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.util.ssl import get_default_no_verify_context

from .const import (
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_VERIFY_MQTT_CERTIFICATE,
)


def rest_url(config: Mapping[str, Any]) -> str | None:
    """REST address of the self-hosted server, or None for the cloud."""
    return (config.get(CONF_OVERRIDE_REST_URL) or "").strip().rstrip("/") or None


def mqtt_kwargs(config: Mapping[str, Any]) -> dict[str, Any]:
    """Extra arguments for create_mqtt_config(); empty for the cloud."""
    url = (config.get(CONF_OVERRIDE_MQTT_URL) or "").strip()
    if not url:
        return {}
    kwargs: dict[str, Any] = {"override_mqtt_url": url}
    if not config.get(CONF_VERIFY_MQTT_CERTIFICATE, True) and url.lower().startswith(
        "mqtts:"
    ):
        # Bumper uses its own certificate authority, which nothing trusts by default.
        # Only for mqtts://: deebot-client would otherwise speak TLS to a plain mqtt:// port.
        kwargs["ssl_context"] = get_default_no_verify_context()
    return kwargs
