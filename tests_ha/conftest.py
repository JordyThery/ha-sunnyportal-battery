"""Home Assistant tests with an in-memory fake of Sunny Portal."""

import asyncio
import copy
from unittest.mock import patch

import pytest

from custom_components.sunnyportal_battery.api import (
    SunnyPortalAuthError,
    SunnyPortalError,
)
from custom_components.sunnyportal_battery.model import BatteryConfig

pytest_plugins = "pytest_homeassistant_custom_component"

REAL_CONFIG = {
    "priorityBasedBatteryCharging": {"isActive": False},
    "forecastBasedBatteryCharging": {
        "isActive": False,
        "minimumStateOfCharge": 0,
        "reducedRange": False,
        "hasHybridInverterWithInitialConfiguration": False,
    },
    "timeframeBasedBatteryCharging": {"isActive": False, "maxChargingPower": 15000, "timeframes": []},
}


class FakePortal:
    def __init__(self):
        self.config = copy.deepcopy(REAL_CONFIG)
        self.puts = []
        self.password = "secret"
        self.put_error = None  # None, "saved" (saves, then 504) or "lost" (504, nothing saved)
        self.get_errors = 0  # the next this-many reads fail with HTTP 500
        self.closed = 0  # clients closed
        self.put_delay = 0  # loop turns a write takes, to let two actions overlap

    def install(self):
        portal = self

        class FakeClient:
            def __init__(self, username, password, session=None):
                self.password = password

            async def login(self):
                if self.password != portal.password:
                    raise SunnyPortalAuthError("bad")

            async def close(self):
                portal.closed += 1

            async def get_plants(self):
                await self.login()
                return [{"id": "40000001", "name": "Example Home"}]

            async def get_battery_config(self, plant_id):
                if portal.get_errors:
                    portal.get_errors -= 1
                    raise SunnyPortalError("GET energymanagement failed with HTTP 500: Internal Server Error")
                return BatteryConfig(copy.deepcopy(portal.config))

            async def set_battery_windows(self, plant_id, *, active, windows, current=None):
                current = current or BatteryConfig(copy.deepcopy(portal.config))
                body = current.put_body(active=active, windows=windows)
                for _ in range(portal.put_delay):  # let other tasks run (time is frozen in these tests)
                    await asyncio.sleep(0)
                portal.puts.append(body)
                if portal.put_error == "lost":
                    raise SunnyPortalError("PUT batteryConfig failed with HTTP 504: Gateway Timeout")
                stored = copy.deepcopy(body["timeframeBasedBatteryCharging"])
                for tf in stored["timeframes"]:  # the real portal returns HH:MM:SS on read
                    tf["timestampStartLocal"] += ":00"
                    tf["timestampEndLocal"] += ":00"
                portal.config["timeframeBasedBatteryCharging"] = {
                    **stored,
                    "maxChargingPower": portal.config["timeframeBasedBatteryCharging"]["maxChargingPower"],
                }
                if portal.put_error == "saved":
                    raise SunnyPortalError("PUT batteryConfig failed with HTTP 504: Gateway Timeout")
                return BatteryConfig(copy.deepcopy(portal.config))

        return [
            patch("custom_components.sunnyportal_battery.SunnyPortalClient", FakeClient),
            patch("custom_components.sunnyportal_battery.config_flow.SunnyPortalClient", FakeClient),
        ]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def one_step_off(request):
    """Switching off takes two writes, five minutes apart. test_switching_off.py covers that; the other tests are
    about what is set and removed, so there it is one write."""
    if request.module.__name__.endswith("test_switching_off"):
        yield
        return

    async def switch_off(self, windows, current):
        await self._put(False, windows, current)

    with patch("custom_components.sunnyportal_battery.coordinator.SunnyPortalCoordinator._switch_off", switch_off):
        yield


@pytest.fixture
def portal():
    fake = FakePortal()
    patches = fake.install()
    for p in patches:
        p.start()
    yield fake
    for p in patches:
        p.stop()
