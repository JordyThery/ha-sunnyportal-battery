"""Writes that seem to fail but land later, windows of the user's own, and actions while Sunny Portal is down."""

import copy
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sunnyportal_battery.const import DOMAIN

from .conftest import REAL_CONFIG
from .test_integration import PREFIX, _press, _setup, _tuesday_evening
from .test_robustness import _at, _fail_and_break_next_read, _morning, _tf


def _tonight(hass):
    return hass.states.get(f"sensor.{PREFIX}_tonight")


def _powers(portal):
    return [tf["chargingPower"] for tf in _tf(portal)["timeframes"]]


def _coordinator(hass):
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data


async def _poll(hass):
    await _coordinator(hass).async_refresh()
    await hass.async_block_till_done()


async def _fail(hass, portal, button):
    """Press a button whose write gets a 504. The reads afterwards work and show the old configuration."""
    portal.put_error = "lost"
    with pytest.raises(HomeAssistantError):
        await _press(hass, button)
    portal.put_error = None


def _land(portal, index=-1):
    """Sunny Portal saves an earlier write after all."""
    body = copy.deepcopy(portal.puts[index]["timeframeBasedBatteryCharging"])
    _tf(portal).update(body)


def _own(day, start, end, power=3000):
    return {
        "isNominalChargingPower": power is None,
        "chargingPower": power or 0,
        "timestampStartLocal": f"{start}:00",
        "timestampEndLocal": f"{end}:00",
        "validDays": [day],
    }


@contextmanager
def _no_retry_delay():
    with patch("custom_components.sunnyportal_battery.coordinator._READ_RETRY_DELAY", 0):
        yield


# ---------- a write that lands after the check reads ----------


async def test_night_saved_after_the_check_is_removed(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _fail(hass, portal, "hold_battery_tonight")
    assert _tonight(hass).state == "off"
    _land(portal)
    await _poll(hass)
    assert _tonight(hass).state == "hold"
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_night_saved_late_is_removed_without_any_read_in_between(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _fail(hass, portal, "hold_battery_tonight")
    _land(portal)
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_replaced_night_stays_shown_until_the_new_one_lands(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await _fail(hass, portal, "charge_battery_tonight")
    assert _tonight(hass).state == "hold"
    assert _tonight(hass).attributes["power"] == 0
    assert _tonight(hass).attributes["confirmed"] is True
    _land(portal)
    await _poll(hass)
    assert _tonight(hass).state == "charge"
    assert _tonight(hass).attributes["power"] == 4000
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


@pytest.mark.parametrize("button", ["charge_battery_tonight", "hold_battery_tonight"])
async def test_pressing_again_after_a_failure(hass: HomeAssistant, portal, freezer, button):
    """The hold that is still in place is not mistaken for the user's own window."""
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await _fail(hass, portal, "charge_battery_tonight")
    await _press(hass, button)
    assert _powers(portal) == [4000 if button.startswith("charge") else 0] * 12
    assert _tonight(hass).state == ("charge" if button.startswith("charge") else "hold")
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_repeated_failures_keep_one_record(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    for _ in range(3):
        await _fail(hass, portal, "charge_battery_tonight")
    assert "previous" not in _coordinator(hass).pending["previous"]
    assert _tonight(hass).state == "hold"


@pytest.mark.parametrize("button", ["cancel_tonight", "clear_all_charging_windows"])
async def test_cancel_after_a_failure_still_removes_a_late_night(hass: HomeAssistant, portal, freezer, button):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _fail(hass, portal, "hold_battery_tonight")
    _land_later = copy.deepcopy(portal.puts[-1]["timeframeBasedBatteryCharging"])
    await _press(hass, button)
    assert _tonight(hass).state == "off"
    _tf(portal).update(_land_later)
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_cancel_after_a_failure_is_forgotten_when_nothing_lands(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await _fail(hass, portal, "charge_battery_tonight")
    await _press(hass, "cancel_tonight")
    assert portal.config == REAL_CONFIG
    assert _tonight(hass).state == "off"
    _at(freezer, 1, 22, 45)
    await _poll(hass)
    assert _coordinator(hass).pending is None


# ---------- dropping an unconfirmed night brings back the one it was to replace ----------


async def _hold_then_lost_charge(hass, portal):
    await _press(hass, "hold_battery_tonight")
    client = _coordinator(hass).client
    with patch.object(client, "set_battery_windows", side_effect=_fail_and_break_next_read(portal)):
        with pytest.raises(HomeAssistantError):
            await _press(hass, "charge_battery_tonight")


async def test_dropped_night_restores_the_replaced_one(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    await _setup(hass)
    await _hold_then_lost_charge(hass, portal)
    _at(freezer, 1, 23, 30)
    await _poll(hass)
    assert _coordinator(hass).pending["confirmed"] is True
    assert _tonight(hass).state == "hold"
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


async def test_restored_night_keeps_what_the_user_changed(hass: HomeAssistant, portal, freezer):
    """A window of the user's own, added while the change was unconfirmed, stays active after the night."""
    _tuesday_evening(freezer)
    entry = await _setup(hass)
    hass.config_entries.async_update_entry(entry, options={"night_end": "04:00"})  # nine blocks: room for an own window
    await hass.async_block_till_done()
    await _hold_then_lost_charge(hass, portal)
    await hass.services.async_call(
        DOMAIN, "add_window", {"start": "12:00", "end": "14:00", "power": 2000, "days": ["Saturday"]}, blocking=True
    )
    _at(freezer, 1, 23, 30)
    await _poll(hass)
    await _morning(hass, freezer)
    assert _powers(portal) == [2000]
    assert _tf(portal)["isActive"] is True


async def test_unconfirmed_nights_survive_a_restart(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    entry = await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await _fail(hass, portal, "charge_battery_tonight")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _tonight(hass).state == "hold"
    _land(portal)
    await _morning(hass, freezer)
    assert portal.config == REAL_CONFIG


# ---------- time-controlled charging is off and the user has windows of their own ----------


@pytest.mark.parametrize("button", ["charge_battery_tonight", "hold_battery_tonight"])
@pytest.mark.parametrize(
    "own",
    [
        _own("Tuesday", "22:00", "24:00"),  # would start at once
        _own("Tuesday", "23:30", "23:45", None),  # nominal power
        _own("Wednesday", "00:00", "01:00"),  # just before the night
        _own("Wednesday", "07:00", "09:00"),  # starts in the minute before the cleanup
    ],
)
async def test_switched_off_own_window_refuses_the_night(hass: HomeAssistant, portal, freezer, button, own):
    _tuesday_evening(freezer)
    _tf(portal)["timeframes"] = [own]
    before = copy.deepcopy(portal.config)
    await _setup(hass)
    with pytest.raises(HomeAssistantError, match="Time-controlled charging is off"):
        await _press(hass, button)
    assert portal.config == before and not portal.puts
    assert _coordinator(hass).pending is None


@pytest.mark.parametrize(
    "own",
    [
        _own("Tuesday", "12:00", "22:00"),  # over
        _own("Wednesday", "07:05", "09:00"),  # after the cleanup
        _own("Saturday", "01:00", "07:00"),
    ],
)
async def test_switched_off_own_window_outside_the_night_is_fine(hass: HomeAssistant, portal, freezer, own):
    _tuesday_evening(freezer)
    _tf(portal)["timeframes"] = [own]
    before = copy.deepcopy(portal.config)
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    assert len(_powers(portal)) == 7
    await _morning(hass, freezer)
    assert _tf(portal)["isActive"] is False
    assert len(_powers(portal)) == len(before["timeframeBasedBatteryCharging"]["timeframes"])


async def test_switched_on_own_window_before_the_night_is_fine(hass: HomeAssistant, portal, freezer):
    _tuesday_evening(freezer)
    _tf(portal).update(isActive=True, timeframes=[_own("Tuesday", "22:00", "24:00")])
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    assert len(_powers(portal)) == 7


# ---------- actions and forms ----------


async def test_actions_exist_while_sunny_portal_is_down(hass: HomeAssistant, portal):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="40000001",
        data={"username": "owner@example.com", "password": "secret", "plant_id": "40000001", "plant_name": "Example"},
    )
    entry.add_to_hass(hass)
    portal.get_errors = 10
    with _no_retry_delay():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    with pytest.raises(HomeAssistantError, match="isn't ready"):
        await hass.services.async_call(DOMAIN, "cancel_tonight", {}, blocking=True)


async def test_actions_exist_without_an_entry(hass: HomeAssistant):
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "hold_tonight")


async def test_failed_write_with_a_nominal_power_window(hass: HomeAssistant, portal, freezer):
    """An own window at nominal power with the same times as a block, on another day."""
    _tuesday_evening(freezer)
    _tf(portal).update(
        isActive=True, timeframes=[_own("Friday", "01:00", "02:00", None), _own("Friday", "01:00", "02:00")]
    )
    await _setup(hass)
    portal.put_error = "saved"
    await _press(hass, "hold_battery_tonight")  # saved despite the error, so no error for the user
    portal.put_error = None
    assert _tonight(hass).state == "hold"


async def test_empty_days_means_every_day(hass: HomeAssistant, portal):
    await _setup(hass)
    window = {"start": "01:00", "end": "02:00", "power": 0, "days": []}
    await hass.services.async_call(DOMAIN, "add_window", window, blocking=True)
    assert len(_tf(portal)["timeframes"][0]["validDays"]) == 7


@pytest.mark.parametrize(
    ("start", "end"), [(1320, 1440), (79200, 86400), ("22:00", "24:00")]
)  # 22:00 and 22:00:00 without quotes in YAML
async def test_unquoted_times(hass: HomeAssistant, portal, start, end):
    await _setup(hass)
    window = {"start": start, "end": end, "power": 0}
    await hass.services.async_call(DOMAIN, "set_windows", {"windows": [window]}, blocking=True)
    stored = _tf(portal)["timeframes"][0]
    assert (stored["timestampStartLocal"], stored["timestampEndLocal"]) == ("22:00:00", "24:00:00")


@pytest.mark.parametrize("start", [7, 2200, True, -60])
async def test_numbers_that_are_no_time_are_refused(hass: HomeAssistant, portal, start):
    await _setup(hass)
    with pytest.raises(Exception) as err:  # noqa: PT011 - Home Assistant's own validation error or ours
        await hass.services.async_call(DOMAIN, "add_window", {"start": start, "end": "23:00"}, blocking=True)
    assert "time" in str(err.value).lower()
    assert not portal.puts


async def test_options_refuse_a_start_at_midnight_end(hass: HomeAssistant, portal):
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"night_start": "24:00", "night_end": "24:00"}
    )
    assert result["errors"] == {"base": "invalid_window"}


@pytest.mark.parametrize(
    "error", [aiohttp.ServerDisconnectedError(), aiohttp.ClientPayloadError(), ValueError("no JSON")]
)
async def test_network_failure_in_the_sign_in_form(hass: HomeAssistant, error):
    """The real client, with SMA ID dropping the connection or answering with something unreadable."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with patch("custom_components.sunnyportal_battery.api.SunnyPortalClient._login", side_effect=error):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "owner@example.com", "password": "secret"}
        )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_night_after_midnight_checks_the_right_day(hass: HomeAssistant, portal, freezer):
    """Pressed at 00:30: Tuesday evening's window is over, Wednesday 00:00-01:00 is running."""
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 2, 0, 30, tzinfo=dt_util.get_default_time_zone())))
    _tf(portal)["timeframes"] = [_own("Tuesday", "22:00", "24:00")]
    await _setup(hass)
    await _press(hass, "hold_battery_tonight")
    await _press(hass, "cancel_tonight")
    _tf(portal)["timeframes"] = [_own("Wednesday", "00:00", "01:00")]
    _tf(portal)["isActive"] = False
    with pytest.raises(HomeAssistantError, match="Time-controlled charging is off"):
        await _press(hass, "hold_battery_tonight")
