"""The yeedi login: yeedi endpoints, yeedi app keys, yeedi organisation.

``auth.py`` replaces three private methods of deebot-client's ``_AuthClient`` (by their
mangled names). If deebot-client renamed one of them, the override would no longer be
called and the login would silently go to Ecovacs with the Ecovacs keys: nobody could
sign in after a Home Assistant update. These tests run the whole login against a fake
yeedi cloud and check what each request carries.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from deebot_client.models import AccountCredentials
from deebot_client.util import md5

from custom_components.yeedi.auth import (
    YEEDI_AUTH_CLIENT_KEY,
    YEEDI_AUTH_CLIENT_SECRET,
    YEEDI_CLIENT_KEY,
    YEEDI_CLIENT_SECRET,
    YeediAuthenticator,
    create_yeedi_rest_config,
)

ACCOUNT = "me@example.com"
PASSWORD_HASH = md5("secret12")


class _Response:
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data
        self.status = 200
        self.headers = {"Content-Type": "application/json"}

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def json(self, content_type: str | None = None) -> dict[str, Any]:
        return self._data


class FakeYeediCloud:
    """Answers the three steps of a login the way the yeedi cloud does."""

    def __init__(self) -> None:
        self.gets: list[tuple[str, dict[str, Any]]] = []
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, *, params: dict[str, Any], timeout: Any = None) -> _Response:
        self.gets.append((url, dict(params)))
        if url.endswith("/user/login"):
            return _Response({"code": "0000", "data": {"accessToken": "at-1", "uid": "uid-1"}})
        if url.endswith("/v1/global/auth/getAuthCode"):
            return _Response({"code": "0000", "data": {"authCode": "code-1"}})
        return _Response({"code": "9999", "msg": f"unexpected {url}"})

    def post(self, url: str, *, json: dict[str, Any], **kwargs: Any) -> _Response:
        self.posts.append((url, dict(json)))
        return _Response({"result": "ok", "userId": "uid-1", "token": "portal-token", "last": 604800000})


def _signed_with(params: dict[str, Any], extra: dict[str, Any], key: str, secret: str) -> bool:
    """Was ``params`` signed with this app key and secret (as the yeedi app signs)?"""
    sent = {k: v for k, v in params.items() if k not in ("authSign", "authAppkey")}
    data = {**extra, **sent}
    text = key + "".join(f"{k}={data[k]}" for k in sorted(data)) + secret
    return params.get("authAppkey") == key and params.get("authSign") == md5(text)


def _authenticator(cloud: FakeYeediCloud, **kwargs: Any) -> YeediAuthenticator:
    config = create_yeedi_rest_config(cloud, device_id="dev123", alpha_2_country="DE")
    return YeediAuthenticator(config, ACCOUNT, PASSWORD_HASH, **kwargs)


async def test_password_login_goes_through_yeedi() -> None:
    cloud = FakeYeediCloud()
    authenticator = _authenticator(cloud)
    try:
        credentials = await authenticator.authenticate()
    finally:
        await authenticator.teardown()

    assert (credentials.token, credentials.user_id) == ("portal-token", "uid-1")
    # 1. Password login: the yeedi login server, the yeedi app, its keys.
    (login_url, login_params), (code_url, code_params) = cloud.gets
    login = urlsplit(login_url)
    assert login.netloc == "gl-de-api.yeedi.com"
    assert "/yd_global_e/1.3.0/" in login.path
    assert login_params["account"] == ACCOUNT
    assert login_params["password"] == PASSWORD_HASH
    meta = authenticator._auth_client._meta  # noqa: SLF001
    assert meta["appCode"] == "yd_global_e"
    assert _signed_with(login_params, meta, YEEDI_CLIENT_KEY, YEEDI_CLIENT_SECRET)
    # 2. Auth code: the yeedi open API, with the yeedi auth keys.
    assert urlsplit(code_url).netloc == "gl-de-openapi.yeedi.com"
    assert code_params["uid"] == "uid-1"
    assert code_params["accessToken"] == "at-1"
    assert _signed_with(
        code_params, {"openId": "global"}, YEEDI_AUTH_CLIENT_KEY, YEEDI_AUTH_CLIENT_SECRET
    )
    # 3. Portal login with the auth code: the yeedi organisation.
    ((portal_url, body),) = cloud.posts
    assert portal_url.startswith("https://portal-eu.ecouser.net/api/users/user.do")
    assert body["todo"] == "loginByItToken"
    assert body["org"] == "ECOYDWW"
    assert body["edition"] == "ECOGLOBLE"
    assert (body["userId"], body["token"], body["country"]) == ("uid-1", "code-1", "DE")


async def test_renewal_from_account_credentials_goes_through_yeedi() -> None:
    """The login of every restart: no password, the stored account credentials."""
    cloud = FakeYeediCloud()
    authenticator = _authenticator(
        cloud, account_credentials=AccountCredentials(access_token="at-1", user_id="uid-1")
    )
    try:
        credentials = await authenticator.authenticate()
    finally:
        await authenticator.teardown()

    assert credentials.token == "portal-token"
    ((code_url, code_params),) = cloud.gets  # no password login
    assert urlsplit(code_url).netloc == "gl-de-openapi.yeedi.com"
    assert code_params["authAppkey"] == YEEDI_AUTH_CLIENT_KEY
    ((_, body),) = cloud.posts
    assert body["org"] == "ECOYDWW"
