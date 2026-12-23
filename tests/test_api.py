"""Client against a local fake of SMA ID (Keycloak) and the Sunny Portal UI API."""

import asyncio
import copy

import aiohttp
import pytest
from aiohttp import web
from sunnyportal_battery import api
from sunnyportal_battery.api import (
    SunnyPortalAuthError,
    SunnyPortalClient,
    SunnyPortalError,
)
from sunnyportal_battery.model import ChargingWindow
from test_model import REAL_CONFIG


def make_app(state):
    async def auth(request):
        state["auth_params"] = dict(request.query)
        return web.Response(
            text='<html><form id="kc-form-login" action="/login-actions/authenticate?session_code=abc&amp;tab_id=1" method="post"></form></html>',
            content_type="text/html",
        )

    async def authenticate(request):
        form = await request.post()
        if state.get("auth_status"):
            return web.Response(status=state["auth_status"], text="Service Unavailable")
        if form.get("password") != "secret":
            return web.Response(status=200, text="Invalid username or password")
        return web.Response(
            status=302, headers={"Location": "https://ennexos.sunnyportal.com/dashboard/initialize?state=x&code=CODE1"}
        )

    async def token(request):
        form = await request.post()
        state.setdefault("token_calls", []).append(dict(form))
        if form["grant_type"] == "authorization_code":
            assert form["code"] == "CODE1" and form["code_verifier"]
        n = len(state["token_calls"])
        if state.get("token_status"):
            return web.Response(status=state["token_status"])
        if state.get("token_text"):
            return web.Response(text=state["token_text"], content_type="text/html")
        if state.get("token_empty"):
            return web.json_response({"error": "nothing"})
        return web.json_response({"access_token": f"AT{n}", "refresh_token": f"RT{n}", "expires_in": 300})

    def authorized(request):
        if state.get("always_401"):
            return False
        expected = state.get("valid_token")
        got = request.headers.get("Authorization")
        return expected is None or got == f"Bearer {expected}"

    async def navigation(request):
        return web.json_response([{"componentId": 40000001, "componentType": "Plant", "name": "Example Home"}])

    async def energymanagement(request):
        if not authorized(request):
            return web.Response(status=401)
        return web.json_response({"batteryManagementConfiguration": state["config"]})

    async def put_battery(request):
        if not authorized(request):
            return web.Response(status=401)
        if state.get("put_delay"):
            await asyncio.sleep(state["put_delay"])
        if state.get("put_status"):
            return web.json_response({"message": "Gateway Timeout", "code": "504"}, status=state["put_status"])
        body = await request.json()
        state.setdefault("puts", []).append(body)
        cfg = state["config"]
        cfg["timeframeBasedBatteryCharging"] = {
            **body["timeframeBasedBatteryCharging"],
            "maxChargingPower": cfg["timeframeBasedBatteryCharging"]["maxChargingPower"],
        }
        return web.Response(status=204)

    app = web.Application()
    app.router.add_get("/auth", auth)
    app.router.add_post("/login-actions/authenticate", authenticate)
    app.router.add_post("/token", token)
    app.router.add_get("/api/v1/navigation", navigation)
    app.router.add_get("/api/v1/plants/{pid}/energymanagement", energymanagement)
    app.router.add_put("/api/v1/plants/{pid}/energymanagement/batteryConfig", put_battery)
    return app


@pytest.fixture
def server():
    state = {"config": copy.deepcopy(REAL_CONFIG)}
    loop = asyncio.new_event_loop()
    runner = web.AppRunner(make_app(state))
    loop.run_until_complete(runner.setup())
    site = web.TCPSite(runner, "127.0.0.1", 0)
    loop.run_until_complete(site.start())
    port = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    patches = {"AUTH_URL": f"{base}/auth", "TOKEN_URL": f"{base}/token", "API_BASE": f"{base}/api/v1"}
    old = {k: getattr(api, k) for k in patches}
    for k, v in patches.items():
        setattr(api, k, v)
    yield loop, state
    for k, v in old.items():
        setattr(api, k, v)
    loop.run_until_complete(runner.cleanup())
    loop.close()


def test_login_read_write_restore(server):
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            assert await client.get_plants() == [{"id": "40000001", "name": "Example Home"}]
            assert state["auth_params"]["code_challenge_method"] == "S256"
            cfg = await client.get_battery_config("40000001")
            assert not cfg.is_active and cfg.windows == [] and cfg.max_charging_power == 15000

            window = ChargingWindow.build("01:00", "07:00", 4000, ["Tuesday"], 15000)
            new = await client.set_battery_windows("40000001", active=True, windows=[window])
            assert new.is_active and new.windows == [window]

            restored = await client.set_battery_windows("40000001", active=False, windows=[])
            assert not restored.is_active and restored.windows == []
            assert state["config"] == REAL_CONFIG
            assert state["puts"][0]["forecastBasedBatteryCharging"] == REAL_CONFIG["forecastBasedBatteryCharging"]
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_refresh_on_401(server):
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            await client.get_battery_config("40000001")  # AT1
            state["valid_token"] = "AT2"  # server now rejects AT1
            await client.get_battery_config("40000001")
            grants = [c["grant_type"] for c in state["token_calls"]]
            assert grants == ["authorization_code", "refresh_token"]
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_bad_password(server):
    loop, _ = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "wrong")
        try:
            with pytest.raises(SunnyPortalAuthError):
                await client.login()
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_gateway_timeout_and_slow_portal(server):
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        window = ChargingWindow.build("01:00", "07:00", 0, ["Thursday"], 15000)
        try:
            state["put_status"] = 504
            with pytest.raises(SunnyPortalError, match="504"):
                await client.set_battery_windows("40000001", active=True, windows=[window])
            state["put_status"] = None
            state["put_delay"] = 1
            old = api._REQUEST_TIMEOUT
            api._REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=0.2)
            try:
                with pytest.raises(SunnyPortalError, match="TimeoutError"):
                    await client.set_battery_windows("40000001", active=True, windows=[window])
            finally:
                api._REQUEST_TIMEOUT = old
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_sign_in_outage_is_not_a_wrong_password(server):
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            state["auth_status"] = 503
            with pytest.raises(SunnyPortalError) as err:
                await client.get_battery_config("40000001")
            assert not isinstance(err.value, SunnyPortalAuthError)
            state["auth_status"] = None
            state["token_status"] = 502
            with pytest.raises(SunnyPortalError) as err:
                await client.get_battery_config("40000001")
            assert not isinstance(err.value, SunnyPortalAuthError)
            state["token_status"] = None
            state["token_empty"] = True
            with pytest.raises(SunnyPortalError) as err:
                await client.get_battery_config("40000001")
            assert not isinstance(err.value, SunnyPortalAuthError)
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_network_error_while_signing_in_is_a_portal_error(server):
    loop, _ = server

    async def run():
        old = api.AUTH_URL
        api.AUTH_URL = "http://127.0.0.1:9/auth"  # nothing listens here
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            with pytest.raises(SunnyPortalError, match="Signing in"):
                await client.get_battery_config("40000001")
        finally:
            api.AUTH_URL = old
            await client.close()

    loop.run_until_complete(run())


def test_second_401_is_an_auth_error_without_plant_id(server):
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            state["always_401"] = True
            with pytest.raises(SunnyPortalAuthError):
                await client.get_battery_config("40000001")
            state["always_401"] = False
            state["put_status"] = 504
            window = ChargingWindow.build("01:00", "07:00", 0, ["Thursday"], 15000)
            with pytest.raises(SunnyPortalError) as err:
                await client.set_battery_windows("40000001", active=True, windows=[window])
            assert "40000001" not in str(err.value)
        finally:
            await client.close()

    loop.run_until_complete(run())


def test_login_wraps_every_failure(server):
    """The sign-in form calls login() directly: it only knows this client's own errors."""
    loop, state = server

    async def run():
        client = SunnyPortalClient("owner@example.com", "secret")
        try:
            state["token_text"] = "<html>Maintenance</html>"
            with pytest.raises(SunnyPortalError, match="Signing in") as err:
                await client.login()
            assert not isinstance(err.value, SunnyPortalAuthError)
        finally:
            await client.close()

    loop.run_until_complete(run())
