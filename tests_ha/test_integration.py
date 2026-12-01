from datetime import datetime

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.sunnyportal_battery.const import DOMAIN

from .conftest import REAL_CONFIG

PREFIX = "sunny_portal_asv_thery_heule"


async def _setup(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "jordy@example.com", "password": "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"]["plant_id"] == "16762589"
    await hass.async_block_till_done()
    return result["result"]


async def test_bad_password(hass: HomeAssistant, portal):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "jordy@example.com", "password": "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_entities(hass: HomeAssistant, portal):
    await _setup(hass)
    assert hass.states.get(f"switch.{PREFIX}_time_controlled_battery_charging").state == "off"
    assert hass.states.get(f"sensor.{PREFIX}_charging_windows").state == "0"
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"
    assert hass.states.get(f"number.{PREFIX}_overnight_charging_power").state == "4000.0"
    for key in ("charge_battery_tonight", "hold_battery_tonight", "cancel_tonight", "clear_all_charging_windows"):
        assert hass.states.get(f"button.{PREFIX}_{key}") is not None


async def test_hold_tonight_and_auto_cleanup(hass: HomeAssistant, portal, freezer):
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 1, 22, 0, tzinfo=dt_util.get_default_time_zone())))
    await _setup(hass)
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{PREFIX}_hold_battery_tonight"}, blocking=True
    )
    tf = portal.config["timeframeBasedBatteryCharging"]
    assert tf["isActive"] is True
    assert tf["timeframes"] == [
        {
            "isNominalChargingPower": False,
            "chargingPower": 0,
            "timestampStartLocal": "01:00:00",
            "timestampEndLocal": "07:00:00",
            "validDays": ["Wednesday"],  # Tuesday 22:00 -> the coming night is Wednesday 01:00
        }
    ]
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "hold"

    # after 07:01 the window is removed and the original state is back
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 2, 7, 2, tzinfo=dt_util.get_default_time_zone())))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert portal.config == REAL_CONFIG
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "off"


async def test_charge_tonight_uses_number_and_cancel(hass: HomeAssistant, portal, freezer):
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 2, 0, 30, tzinfo=dt_util.get_default_time_zone())))
    await _setup(hass)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": f"number.{PREFIX}_overnight_charging_power", "value": 3000}, blocking=True
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{PREFIX}_charge_battery_tonight"}, blocking=True
    )
    tf = portal.config["timeframeBasedBatteryCharging"]["timeframes"]
    assert tf[0]["chargingPower"] == 3000 and tf[0]["validDays"] == ["Wednesday"]  # 00:30 Wed -> tonight is Wed
    assert hass.states.get(f"sensor.{PREFIX}_tonight").state == "charge"
    await hass.services.async_call("button", "press", {"entity_id": f"button.{PREFIX}_cancel_tonight"}, blocking=True)
    assert portal.config == REAL_CONFIG


async def test_existing_windows_are_kept(hass: HomeAssistant, portal, freezer):
    freezer.move_to(dt_util.as_utc(datetime(2026, 12, 1, 22, 0, tzinfo=dt_util.get_default_time_zone())))
    await _setup(hass)
    await hass.services.async_call(
        DOMAIN, "add_window", {"start": "13:00", "end": "15:00", "power": 2000, "days": ["Sat", "Sun"]}, blocking=True
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{PREFIX}_hold_battery_tonight"}, blocking=True
    )
    assert len(portal.config["timeframeBasedBatteryCharging"]["timeframes"]) == 2
    await hass.services.async_call("button", "press", {"entity_id": f"button.{PREFIX}_cancel_tonight"}, blocking=True)
    tf = portal.config["timeframeBasedBatteryCharging"]
    assert (
        tf["isActive"] is True
        and len(tf["timeframes"]) == 1
        and tf["timeframes"][0]["timestampStartLocal"] == "13:00:00"
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{PREFIX}_clear_all_charging_windows"}, blocking=True
    )
    assert portal.config == REAL_CONFIG


async def test_switch_and_validation(hass: HomeAssistant, portal):
    await _setup(hass)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": f"switch.{PREFIX}_time_controlled_battery_charging"}, blocking=True
        )
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "add_window", {"start": "07:00", "end": "01:00", "power": 1000}, blocking=True
        )
    await hass.services.async_call(
        DOMAIN, "set_windows", {"windows": [{"start": "01:00", "end": "07:00", "power": 4000}]}, blocking=True
    )
    assert hass.states.get(f"switch.{PREFIX}_time_controlled_battery_charging").state == "on"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": f"switch.{PREFIX}_time_controlled_battery_charging"}, blocking=True
    )
    tf = portal.config["timeframeBasedBatteryCharging"]
    assert tf["isActive"] is False and len(tf["timeframes"]) == 1


async def test_options(hass: HomeAssistant, portal):
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"night_start": "0:30", "night_end": "06:00", "night_power": 3500}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["night_start"] == "00:30"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"night_start": "07:00", "night_end": "06:00", "night_power": 3500}
    )
    assert result["errors"] == {"base": "invalid_window"}
