"""Switching time-controlled charging off: the Home Manager only picks up a change while it is on, so what it still
has is replaced by a harmless window first, and the feature goes off five minutes later."""

import copy
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.sunnyportal_battery.const import DOMAIN

from .conftest import REAL_CONFIG
from .test_daytime import _at, _go, _press, _slots, _state
from .test_integration import PREFIX, _setup

PARTING = [("03:00", "03:05", 0, ["Tuesday"])]  # set on Saturday the 5th
OWN = {"start": "20:00", "end": "21:00", "power": 1000, "days": ["Monday"]}
OWN_SLOT = ("20:00", "21:00", 1000, ["Monday"])


def _active(portal):
    return portal.config["timeframeBasedBatteryCharging"]["isActive"]


def _switch(hass):
    return hass.states.get(f"switch.{PREFIX}_time_controlled_battery_charging").state


async def _held(hass, freezer):
    _at(freezer, 5, 12)
    entry = await _setup(hass)
    await _press(hass, "hold_battery_today")
    return entry


async def _with_own_window_off(hass, freezer):
    """One window of the user's own, switched off."""
    _at(freezer, 5, 9)
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "add_window", OWN, blocking=True)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": f"switch.{PREFIX}_time_controlled_battery_charging"}, blocking=True
    )
    return entry


async def test_cancel_while_running(hass: HomeAssistant, portal, freezer):
    await _held(hass, freezer)
    await _press(hass, "cancel_today")
    assert _active(portal) is True and _slots(portal) == PARTING
    assert _state(hass, "today").state == "off" and _switch(hass) == "off"
    assert _state(hass, "charging_windows").state == "0"
    await _go(hass, freezer, 5, 12, 4)
    assert _active(portal) is True
    await _go(hass, freezer, 5, 12, 6)
    assert portal.config == REAL_CONFIG
    puts = len(portal.puts)
    await _go(hass, freezer, 5, 12, 30)
    assert len(portal.puts) == puts


async def test_cleanup_after_the_window(hass: HomeAssistant, portal, freezer):
    await _held(hass, freezer)
    await _go(hass, freezer, 5, 17, 2)
    assert _slots(portal) == PARTING
    await _go(hass, freezer, 5, 17, 8)
    assert portal.config == REAL_CONFIG


async def test_own_windows_come_back_switched_off(hass: HomeAssistant, portal, freezer):
    await _with_own_window_off(hass, freezer)
    assert _slots(portal) == PARTING
    assert _switch(hass) == "off" and _state(hass, "charging_windows").state == "1"
    await _go(hass, freezer, 5, 9, 6)
    assert _active(portal) is False and _slots(portal) == [OWN_SLOT]
    await _press(hass, "hold_battery_today")
    assert _active(portal) is True and len(_slots(portal)) == 2
    await _press(hass, "cancel_today")
    assert _slots(portal) == PARTING
    await _go(hass, freezer, 5, 9, 12)
    assert _active(portal) is False and _slots(portal) == [OWN_SLOT]


async def test_new_plan_before_it_is_off(hass: HomeAssistant, portal, freezer):
    await _with_own_window_off(hass, freezer)
    await _press(hass, "hold_battery_today")
    wanted = [OWN_SLOT, ("11:00", "17:00", 0, ["Saturday"])]
    assert _active(portal) is True and _slots(portal) == wanted
    await _go(hass, freezer, 5, 9, 10)
    assert _active(portal) is True and _slots(portal) == wanted


async def test_change_before_it_is_off(hass: HomeAssistant, portal, freezer):
    await _with_own_window_off(hass, freezer)
    await _press(hass, "clear_all_charging_windows")
    assert _slots(portal) == PARTING
    await _go(hass, freezer, 5, 9, 6)
    assert portal.config == REAL_CONFIG


async def test_clear_also_when_off(hass: HomeAssistant, portal, freezer):
    """The Home Manager may still have windows from an earlier version."""
    _at(freezer, 5, 9)
    await _setup(hass)
    await _press(hass, "clear_all_charging_windows")
    assert _slots(portal) == PARTING
    await _go(hass, freezer, 5, 9, 6)
    assert portal.config == REAL_CONFIG


async def test_other_window_stays_on(hass: HomeAssistant, portal, freezer):
    """With a window of the user's own switched on, one write is enough."""
    _at(freezer, 5, 9)
    await _setup(hass)
    await hass.services.async_call(DOMAIN, "add_window", OWN, blocking=True)
    await _press(hass, "hold_battery_today")
    await _press(hass, "cancel_today")
    assert _active(portal) is True and _slots(portal) == [OWN_SLOT]


async def test_restart_in_between(hass: HomeAssistant, portal, freezer):
    entry = await _with_own_window_off(hass, freezer)
    await hass.config_entries.async_unload(entry.entry_id)
    await _go(hass, freezer, 5, 9, 30)
    assert _slots(portal) == PARTING
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _switch(hass) == "off" and _state(hass, "charging_windows").state == "1"
    await _go(hass, freezer, 5, 9, 31)
    assert _active(portal) is False and _slots(portal) == [OWN_SLOT]


async def test_second_step_is_retried(hass: HomeAssistant, portal, freezer):
    await _held(hass, freezer)
    await _press(hass, "cancel_today")
    portal.put_error = "lost"
    await _go(hass, freezer, 5, 12, 6)
    assert _slots(portal) == PARTING
    portal.put_error = None
    await _go(hass, freezer, 5, 12, 17)
    assert portal.config == REAL_CONFIG


async def test_first_step_lost(hass: HomeAssistant, portal, freezer):
    """Nothing was saved: the hold stays, and is removed after the window as usual."""
    await _held(hass, freezer)
    portal.put_error = "lost"
    with pytest.raises(HomeAssistantError):
        await _press(hass, "cancel_today")
    assert _state(hass, "today").state == "hold" and len(_slots(portal)) == 1
    portal.put_error = None
    await _go(hass, freezer, 5, 12, 6)
    assert _slots(portal) == [("11:00", "17:00", 0, ["Saturday"])]
    await _go(hass, freezer, 5, 17, 2)
    await _go(hass, freezer, 5, 17, 8)
    assert portal.config == REAL_CONFIG


async def test_first_step_saved_late(hass: HomeAssistant, portal, freezer):
    await _held(hass, freezer)
    portal.put_error = "lost"
    with pytest.raises(HomeAssistantError):
        await _press(hass, "cancel_today")
    portal.put_error = None
    await _go(hass, freezer, 5, 12, 6)
    late = copy.deepcopy(portal.puts[-1]["timeframeBasedBatteryCharging"])
    portal.config["timeframeBasedBatteryCharging"].update(late)
    await _go(hass, freezer, 5, 12, 17)
    assert portal.config == REAL_CONFIG


async def test_changed_in_sunny_portal_meanwhile(hass: HomeAssistant, portal, freezer):
    entry = await _held(hass, freezer)
    await _press(hass, "cancel_today")
    portal.config["timeframeBasedBatteryCharging"]["timeframes"][0].update(
        chargingPower=2000, timestampStartLocal="10:00:00", timestampEndLocal="11:00:00"
    )
    await _go(hass, freezer, 5, 12, 6)
    assert _active(portal) is True and _slots(portal) == [("10:00", "11:00", 2000, ["Tuesday"])]
    assert "parting" not in entry.runtime_data._stored


async def test_plan_in_blocks_from_an_earlier_version(hass: HomeAssistant, portal, freezer):
    entry = await _held(hass, freezer)
    coordinator = entry.runtime_data
    day = portal.config["timeframeBasedBatteryCharging"]
    first = day["timeframes"][0]
    blocks = [{**first, "timestampStartLocal": f"{h}:00", "timestampEndLocal": f"{h + 1}:00"} for h in range(11, 17)]
    day["timeframes"] = copy.deepcopy(blocks)
    coordinator.pending["windows"] = blocks
    await coordinator.async_refresh()
    assert _state(hass, "today").state == "hold"
    await _press(hass, "cancel_today")
    with patch("custom_components.sunnyportal_battery.coordinator._OFF_DELAY", timedelta(0)):
        await _go(hass, freezer, 5, 12, 6)
    assert portal.config == REAL_CONFIG
