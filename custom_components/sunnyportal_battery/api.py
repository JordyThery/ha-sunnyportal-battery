"""Async client for Sunny Portal powered by ennexOS (SMA ID login + battery config).

The login mirrors the Sunny Portal web app's PKCE OAuth2 flow against SMA ID (Keycloak).
Approach based on MauroDruwel/SMA-ennexOS-cloud (MIT).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import time
from html import unescape
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import aiohttp

from .const import API_BASE, AUTH_URL, CLIENT_ID, PORTAL_ORIGIN, REDIRECT_URI, TOKEN_URL
from .model import BatteryConfig, ChargingWindow

_LOGGER = logging.getLogger(__name__)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
# Sunny Portal sometimes takes minutes before answering 504; don't wait that long.
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60)
_RETRY = object()

_API_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": PORTAL_ORIGIN,
    "Referer": f"{PORTAL_ORIGIN}/",
}
_FORM_ACTION_RE = re.compile(r'<form[^>]*\saction=["\']([^"\']+)["\']', re.IGNORECASE)
_PLANT_RE = re.compile(r"/plants/[^/]+")


def _safe_path(path: str) -> str:
    """The API path without the plant ID, for errors and logs that people paste into issues."""
    return _PLANT_RE.sub("/plants/<plant>", path)


class SunnyPortalError(Exception):
    """Generic Sunny Portal error."""


class SunnyPortalAuthError(SunnyPortalError):
    """Login failed or the credentials were rejected."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _pkce() -> tuple[str, str]:
    verifier = _b64url(os.urandom(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


class SunnyPortalClient:
    """Minimal async client: login, list plants, read and write the battery configuration."""

    def __init__(self, username: str, password: str, session: aiohttp.ClientSession | None = None) -> None:
        self._username = username
        self._password = password
        self._session = session
        self._own_session = session is None
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # A private cookie jar keeps the SMA ID login cookies away from other integrations.
            self._session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(), headers=_BROWSER_HEADERS)
            self._own_session = True
        return self._session

    async def close(self) -> None:
        if self._own_session and self._session and not self._session.closed:
            await self._session.close()

    # ---------- authentication ----------

    async def login(self) -> None:
        """Sign in. Every failure is a SunnyPortalError, also a dropped connection or an unreadable answer."""
        try:
            await self._login()
        except (TimeoutError, aiohttp.ClientError, KeyError, ValueError) as err:
            raise SunnyPortalError(f"Signing in to SMA ID failed: {type(err).__name__} {err}".strip()) from err

    async def _login(self) -> None:
        session = await self._get_session()
        # Start without SMA ID's cookies: with a session still signed in, SMA ID would skip the login form.
        session.cookie_jar.clear()
        verifier, challenge = _pkce()
        params = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid profile",
            "state": _b64url(os.urandom(24)),
            "nonce": _b64url(os.urandom(24)),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        async with session.get(AUTH_URL, params=params, timeout=_REQUEST_TIMEOUT) as resp:
            if resp.status != 200:
                raise SunnyPortalError(f"SMA ID login page returned HTTP {resp.status}")
            html = await resp.text()
        match = _FORM_ACTION_RE.search(html)
        if not match:
            raise SunnyPortalError("SMA ID login form not found")
        form_url = urljoin(AUTH_URL, unescape(match.group(1)))

        async with session.post(
            form_url,
            data={"username": self._username, "password": self._password, "credentialId": ""},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            allow_redirects=False,
            timeout=_REQUEST_TIMEOUT,
        ) as resp:
            location = resp.headers.get("Location")
            if resp.status == 200:
                # the form is shown again: the username or password was rejected
                raise SunnyPortalAuthError("SMA ID rejected the username or password")
            if resp.status not in (302, 303) or not location:
                # an outage, rate limit or other page is not a wrong password
                raise SunnyPortalError(f"SMA ID sign-in returned HTTP {resp.status}")
        code = parse_qs(urlparse(location).query).get("code", [None])[0]
        if not code:
            raise SunnyPortalAuthError("SMA ID did not return an authorization code")

        await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
                "client_id": CLIENT_ID,
            }
        )

    async def _refresh(self) -> None:
        if not self._refresh_token:
            await self.login()
            return
        try:
            await self._token_request(
                {"grant_type": "refresh_token", "refresh_token": self._refresh_token, "client_id": CLIENT_ID}
            )
        except SunnyPortalError:
            await self.login()

    async def _token_request(self, data: dict[str, str]) -> None:
        session = await self._get_session()
        async with session.post(
            TOKEN_URL,
            data=data,
            headers={"Origin": PORTAL_ORIGIN, "Referer": f"{PORTAL_ORIGIN}/"},
            timeout=_REQUEST_TIMEOUT,
        ) as resp:
            if resp.status in (400, 401):
                raise SunnyPortalAuthError(f"Token request was refused with HTTP {resp.status}")
            if resp.status != 200:
                raise SunnyPortalError(f"Token request failed with HTTP {resp.status}")
            payload = await resp.json(content_type=None)
        if not isinstance(payload, dict) or not payload.get("access_token"):
            raise SunnyPortalError("Token answer without an access token")
        self._access_token = payload["access_token"]
        self._refresh_token = payload.get("refresh_token", self._refresh_token)
        self._expires_at = time.monotonic() + int(payload.get("expires_in", 300)) - 30

    async def _ensure_token(self) -> None:
        async with self._lock:
            if not self._access_token:
                await self.login()
            elif time.monotonic() >= self._expires_at:
                await self._refresh()

    # ---------- API ----------

    async def _request(self, method: str, path: str, json_body: Any = None) -> Any:
        # A network error while signing in or refreshing the token is a Sunny Portal error like any other,
        # so callers retry it instead of failing with an unexpected error.
        try:
            await self._ensure_token()
        except SunnyPortalError:
            raise
        except (TimeoutError, aiohttp.ClientError, KeyError, ValueError) as err:
            raise SunnyPortalError(f"Signing in to SMA ID failed: {type(err).__name__} {err}".strip()) from err
        session = await self._get_session()
        for attempt in (1, 2):
            headers = {**_API_HEADERS, "Authorization": f"Bearer {self._access_token}"}
            if json_body is not None:
                headers["Content-Type"] = "application/json"
            try:
                return_value = await self._send(session, method, path, json_body, headers, attempt)
            except (TimeoutError, aiohttp.ClientError) as err:
                raise SunnyPortalError(f"{method} {_safe_path(path)} failed: {type(err).__name__} {err}".strip()) from err
            if return_value is _RETRY:
                continue
            return return_value
        raise AssertionError("unreachable")

    async def _send(
        self, session: aiohttp.ClientSession, method: str, path: str, json_body: Any, headers: dict, attempt: int
    ) -> Any:
        async with session.request(
            method, f"{API_BASE}{path}", json=json_body, headers=headers, timeout=_REQUEST_TIMEOUT
        ) as resp:
            if resp.status == 401 and attempt == 1:
                async with self._lock:
                    await self._refresh()
                return _RETRY
            if resp.status == 401:
                raise SunnyPortalAuthError("Access denied after refreshing the token")
            if resp.status >= 400:
                text = (await resp.text())[:300]
                raise SunnyPortalError(f"{method} {_safe_path(path)} failed with HTTP {resp.status}: {text}")
            if resp.status == 204:
                return None
            text = await resp.text()
            if not text:
                return None
            try:
                return await resp.json(content_type=None)
            except (aiohttp.ContentTypeError, ValueError):
                return text

    async def get_plants(self) -> list[dict[str, str]]:
        """Return [{'id': ..., 'name': ...}] for the plants of this account."""
        nav = await self._request("GET", "/navigation")
        items = nav if isinstance(nav, list) else [nav]
        plants = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("componentType") in (None, "Plant") and "componentId" in item:
                plants.append({"id": str(item["componentId"]), "name": item.get("name") or str(item["componentId"])})
        return plants

    async def get_battery_config(self, plant_id: str) -> BatteryConfig:
        data = await self._request("GET", f"/plants/{plant_id}/energymanagement")
        if not isinstance(data, dict) or "batteryManagementConfiguration" not in data:
            raise SunnyPortalError("Unexpected energy management response")
        return BatteryConfig(data["batteryManagementConfiguration"])

    async def set_battery_windows(
        self, plant_id: str, *, active: bool, windows: list[ChargingWindow], current: BatteryConfig | None = None
    ) -> BatteryConfig:
        """Replace the time-controlled charging windows and return the config as read back."""
        current = current or await self.get_battery_config(plant_id)
        body = current.put_body(active=active, windows=windows)
        _LOGGER.debug("PUT batteryConfig: %s", body)
        await self._request("PUT", f"/plants/{plant_id}/energymanagement/batteryConfig", body)
        return await self.get_battery_config(plant_id)
