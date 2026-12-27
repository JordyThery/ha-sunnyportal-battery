"""Hold battery today: today's daytime window only, next to the nights."""

import copy
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.sunnyportal_battery.const import DOMAIN

from .conftest import REAL_CONFIG
from .test_integration import PREFIX, _setup


def _at(freezer, day, hour, minute=0):  # December 2026: the 5th is a Saturday
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, day, hour, minute, tzinfo=dt_util.get_default_time_zone())))


async def _go(hass, freezer, day, hour, minute=0):
    _at(freezer, day, hour, minute)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _press(hass, key):
    await hass.services.async_call("button", "press", {"entity_id": f"button.{PREFIX}_{key}"}, blocking=True)


def _state(hass, key):
    return hass.states.get(f"sensor.{PREFIX}_{key}")


def _slots(portal):
    return [
        (t["timestampStartLocal"][:5], t["timestampEndLocal"][:5], t["chargingPower"], t["validDays"])
        for t in portal.config["timeframeBasedBatteryCharging"]["timeframes"]
    ]


async def test_hold_today_and_auto_cleanup(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 9)
    await _setup(hass)
    assert _state(hass, "today").attributes["day_start"] == "11:00"
    await _press(hass, "hold_battery_today")
    assert _slots(portal) == [
        (f"{m // 60}:{m % 60:02d}", f"{(m + 30) // 60}:{(m + 30) % 60:02d}", 0, ["Saturday"]) for m in range(660, 1020, 30)
    ]
    assert _state(hass, "today").state == "hold"
    assert _state(hass, "today").attributes["window"] == "Sat 11:00-17:00 @ 0 W"
    assert _state(hass, "tonight").state == "off"
    await _go(hass, freezer, 5, 16, 59)
    assert _state(hass, "today").state == "hold"
    await _go(hass, freezer, 5, 17, 2)
    assert portal.config == REAL_CONFIG
    assert _state(hass, "today").state == "off"


async def test_while_running_and_cancel(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 13, 20)
    await _setup(hass)
    await hass.services.async_call(DOMAIN, "hold_today", {}, blocking=True)
    assert _slots(portal)[0][3] == ["Saturday"]
    await _press(hass, "cancel_tonight")  # the other kind: does nothing
    assert _state(hass, "today").state == "hold"
    await hass.services.async_call(DOMAIN, "cancel_today", {}, blocking=True)
    assert portal.config == REAL_CONFIG


async def test_refused_after_the_window(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 17)
    await _setup(hass)
    with pytest.raises(HomeAssistantError, match="already ended at 17:00"):
        await _press(hass, "hold_battery_today")
    assert portal.puts == []


async def test_night_and_day_never_replace_each_other(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 0, 30)
    await _setup(hass)
    await _press(hass, "charge_battery_tonight")
    before = copy.deepcopy(portal.config)
    with pytest.raises(HomeAssistantError, match="Cancel tonight first"):
        await _press(hass, "hold_battery_today")
    await _press(hass, "cancel_today")
    assert portal.config == before and _state(hass, "tonight").state == "charge"
    await _go(hass, freezer, 5, 7, 2)
    assert portal.config == REAL_CONFIG
    await _press(hass, "hold_battery_today")
    before = copy.deepcopy(portal.config)
    with pytest.raises(HomeAssistantError, match="Cancel today first"):
        await _press(hass, "hold_battery_tonight")
    assert portal.config == before
    await _go(hass, freezer, 5, 17, 2)
    await _press(hass, "hold_battery_tonight")
    assert _slots(portal)[0] == ("01:00", "01:30", 0, ["Sunday"])


async def test_removed_after_a_restart(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 10)
    entry = await _setup(hass)
    await _press(hass, "hold_battery_today")
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    _at(freezer, 5, 18)  # Home Assistant was off when the window ended
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert portal.config == REAL_CONFIG


async def test_own_window_is_left_alone(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 9)
    await _setup(hass)
    await hass.services.async_call(
        DOMAIN, "add_window", {"start": "13:00", "end": "15:00", "power": 2000, "days": ["Sat"]}, blocking=True
    )
    before = copy.deepcopy(portal.config)
    with pytest.raises(HomeAssistantError, match="left alone"):
        await _press(hass, "hold_battery_today")
    assert portal.config == before


async def test_late_save_is_still_removed(hass: HomeAssistant, portal, freezer):
    """Sunny Portal reports an error and saves the windows minutes later, after Cancel today."""
    _at(freezer, 5, 10)
    await _setup(hass)
    portal.put_error = "lost"
    with pytest.raises(HomeAssistantError):
        await _press(hass, "hold_battery_today")
    late = copy.deepcopy(portal.puts[-1]["timeframeBasedBatteryCharging"])
    portal.put_error = None
    assert _state(hass, "today").state == "off"
    await _press(hass, "cancel_today")
    portal.config["timeframeBasedBatteryCharging"].update(late)
    await _go(hass, freezer, 5, 10, 16)
    assert _state(hass, "today").state == "hold"
    await _go(hass, freezer, 5, 17, 2)
    assert portal.config == REAL_CONFIG


async def test_night_stored_before_this_version(hass: HomeAssistant, portal, freezer):
    """A night set by an older version has no kind: it stays a night and is removed as usual."""
    _at(freezer, 4, 22)
    entry = await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    coordinator = entry.runtime_data
    coordinator.pending.pop("kind")
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert _state(hass, "tonight").state == "hold" and _state(hass, "today").state == "off"
    await _go(hass, freezer, 5, 7, 2)
    assert portal.config == REAL_CONFIG


async def test_options(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 9)
    entry = await _setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    times = {"night_start": "01:00", "night_end": "07:00"}
    bad = await hass.config_entries.options.async_configure(
        flow["flow_id"], {**times, "day_start": "17:00", "day_end": "11:00"}
    )
    assert bad["errors"] == {"base": "invalid_window"}
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {**times, "day_start": "12:00", "day_end": "14:00"}
    )
    await hass.async_block_till_done()
    await _press(hass, "hold_battery_today")
    assert [s[:2] for s in _slots(portal)][:2] == [("12:00", "12:20"), ("12:20", "12:40")] and len(_slots(portal)) == 6


async def test_night_after_a_failed_cleanup(hass: HomeAssistant, portal, freezer):
    """The windows couldn't be removed at 17:01: the night can still be set, and takes them out."""
    _at(freezer, 5, 9)
    await _setup(hass)
    await _press(hass, "hold_battery_today")
    portal.get_errors = 20
    with patch("custom_components.sunnyportal_battery.coordinator._READ_RETRY_DELAY", 0):
        await _go(hass, freezer, 5, 17, 2)
    portal.get_errors = 0
    assert len(_slots(portal)) == 12
    await _press(hass, "charge_battery_tonight")
    assert {s[3][0] for s in _slots(portal)} == {"Sunday"} and _state(hass, "tonight").state == "charge"
    await _go(hass, freezer, 6, 7, 2)
    assert portal.config == REAL_CONFIG


async def test_own_window_while_all_are_in_use(hass: HomeAssistant, portal, freezer):
    _at(freezer, 5, 9)
    await _setup(hass)
    await _press(hass, "hold_battery_today")
    before = copy.deepcopy(portal.config)
    with pytest.raises(HomeAssistantError, match="Cancel that first"):
        await hass.services.async_call(
            DOMAIN, "add_window", {"start": "20:00", "end": "21:00", "power": 0, "days": ["Mon"]}, blocking=True
        )
    assert portal.config == before
