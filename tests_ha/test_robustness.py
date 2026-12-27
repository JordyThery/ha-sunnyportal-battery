"""Simultaneous actions, late saves, the morning cleanup and failed reads."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.sunnyportal_battery.const import DOMAIN

from .conftest import REAL_CONFIG
from .test_integration import PREFIX, _press, _setup, _tuesday_evening


def _at(freezer, day, hour, minute=0):
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, day, hour, minute, tzinfo=dt_util.get_default_time_zone())))


def _tf(portal):
    return portal.config["timeframeBasedBatteryCharging"]


async def _morning(hass, freezer):
    _at(freezer, 2, 7, 2)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_hold_and_charge_at_once_end_consistent(hass: HomeAssistant, portal, freezer):
    """Two presses at the same moment: one night in Sunny Portal, matching Tonight, removed in the morning."""
    _tuesday_evening(freezer)
    await _setup(hass)
    portal.put_delay = 20
    await asyncio.gather(_press(hass, "hold_battery_tonight"), _press(hass, "charge_battery_tonight"))
    powers = {tf["chargingPower"] for tf in _tf(portal)["timeframes"]}
    assert len(_tf(portal)["timeframes"]) == 12 and len(powers) == 1
    state = hass.states.get(f"sensor.{PREFIX}_tonight").state
    assert state == ("hold" if powers == {0} else "charge")
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_charge_replaces_hold_in_one_write(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    puts = len(portal.puts)
    await _press(hass, "charge_battery_tonight")
    assert len(portal.puts) == puts + 1
    assert {tf["chargingPower"] for tf in _tf(portal)["timeframes"]} == {4000}
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "charge"


async def test_failed_switch_keeps_the_hold(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "charge_tonight", {"power": 20000}, blocking=True)  # above the maximum
    assert {tf["chargingPower"] for tf in _tf(portal)["timeframes"]} == {0}
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "hold"
    portal.put_error = "lost"
    with pytest.raises(HomeAssistantError):
        await _press(hass, "charge_battery_tonight")
    portal.put_error = None
    assert {tf["chargingPower"] for tf in _tf(portal)["timeframes"]} == {0}
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "hold"
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_late_save_is_still_removed(hass: HomeAssistant, portal, freezer):
    """The write timed out and the check read failed too; Sunny Portal saved it afterwards."""
    _tuesday_evening(freezer)
    await _setup(hass)
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    with patch.object(coordinator.client, "set_battery_windows", side_effect=_fail_and_break_next_read(portal)):
        with pytest.raises(HomeAssistantError):
            await _press(hass, "hold_battery_tonight")
    assert coordinator.pending is not None
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"  # not confirmed yet
    # Sunny Portal saves it after all; the next read confirms it
    _tf(portal).update(
        isActive=True,
        timeframes=[
            {
                "isNominalChargingPower": False,
                "chargingPower": 0,
                "timestampStartLocal": f"{m // 60:02d}:{m % 60:02d}:00",
                "timestampEndLocal": f"{(m + 30) // 60:02d}:{(m + 30) % 60:02d}:00",
                "validDays": ["Wednesday"],
            }
            for m in range(60, 420, 30)
        ],
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "hold"
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


def _fail_and_break_next_read(portal):
    from custom_components.sunnyportal_battery.api import SunnyPortalError

    async def fail(*args, **kwargs):
        portal.get_errors = 2  # the check read and the one after it fail: the outcome stays unknown
        raise SunnyPortalError("PUT batteryConfig failed with HTTP 504: Gateway Timeout")

    return fail


async def test_unconfirmed_night_is_dropped_when_it_never_arrives(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    with patch.object(coordinator.client, "set_battery_windows", side_effect=_fail_and_break_next_read(portal)):
        with pytest.raises(HomeAssistantError):
            await _press(hass, "hold_battery_tonight")
    assert coordinator.pending is not None
    _at(freezer, 1, 22, 45)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.pending is None
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"


async def test_cleanup_keeps_feature_on_after_own_window(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    entry = await _setup(hass)
    hass.config_entries.async_update_entry(entry, options={"night_end": "04:00"})  # nine blocks: room for an own window
    await hass.async_block_till_done()
    await _press(hass, "hold_battery_tonight")
    await hass.services.async_call(
        DOMAIN, "add_window", {"start": "12:00", "end": "14:00", "power": 2000, "days": ["Saturday"]}, blocking=True
    )
    await _morning(hass, freezer)
    assert _tf(portal)["isActive"] is True
    assert len(_tf(portal)["timeframes"]) == 1


async def test_cleanup_respects_switch_off_during_night(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await hass.services.async_call(
        DOMAIN, "add_window", {"start": "12:00", "end": "14:00", "power": 2000, "days": ["Saturday"]}, blocking=True
    )
    await _press(hass, "hold_battery_tonight")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": f"switch.{PREFIX}_time_controlled_battery_charging"}, blocking=True
    )
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"  # nothing in effect
    await _morning(hass, freezer)
    assert _tf(portal)["isActive"] is False
    assert len(_tf(portal)["timeframes"]) == 1


async def test_set_windows_replacing_the_night_forgets_it(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await hass.services.async_call(
        DOMAIN, "set_windows", {"windows": [{"start": "12:00", "end": "14:00", "power": 2000}]}, blocking=True
    )
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"
    await _morning(hass, freezer)
    assert len(_tf(portal)["timeframes"]) == 1 and _tf(portal)["isActive"] is True


async def test_failed_poll_keeps_buttons_and_tonight(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    with patch("custom_components.sunnyportal_battery.coordinator._READ_RETRY_DELAY", 0):
        portal.get_errors = 1  # retried once: still a success
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        portal.get_errors = 2
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "hold"
    assert hass.states.get(f"button.{PREFIX}_cancel_tonight").state != "unavailable"
    await _press(hass, "cancel_tonight")
    assert portal.config == REAL_CONFIG


async def test_cleanup_retries_after_any_error(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    with (
        patch.object(coordinator.client, "get_battery_config", side_effect=OSError("network down")),
        patch("custom_components.sunnyportal_battery.coordinator._READ_RETRY_DELAY", 0),
    ):
        await _morning(hass, freezer)
    assert coordinator.pending is not None  # still known, retried later
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert coordinator.pending is None
    assert portal.config == REAL_CONFIG


async def test_options_no_longer_ask_for_power(hass: HomeAssistant, portal):
    entry = await _setup(hass)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": f"number.{PREFIX}_overnight_charging_power", "value": 3000}, blocking=True
    )
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "night_power" not in {str(k) for k in result["data_schema"].schema}
    await hass.config_entries.options.async_configure(result["flow_id"], {"night_start": "01:00", "night_end": "07:00"})
    await hass.async_block_till_done()
    assert hass.states.get(f"number.{PREFIX}_overnight_charging_power").state == "3000.0"


async def test_reauth_with_other_account_is_refused(hass: HomeAssistant, portal):
    entry = await _setup(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_REAUTH, "entry_id": entry.entry_id}, data=entry.data
    )
    with patch(
        "custom_components.sunnyportal_battery.config_flow._login",
        return_value=(_Closable(), [{"id": "49999999", "name": "Other"}]),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "other@example.com", "password": "secret"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "wrong_account"}


class _Closable:
    async def close(self):
        pass


async def test_failed_setup_closes_the_client(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    entry = await _setup(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    closed = portal.closed
    portal.get_errors = 10
    with patch("custom_components.sunnyportal_battery.coordinator._READ_RETRY_DELAY", 0):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    assert portal.closed == closed + 1
