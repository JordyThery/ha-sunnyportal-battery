"""Sunny Portal Battery: control Sunny Home Manager battery charging windows from Home Assistant."""

from __future__ import annotations

from typing import Any

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import SunnyPortalClient
from .const import DOMAIN, STORAGE_VERSION, WEEKDAYS
from .coordinator import SunnyPortalCoordinator
from .model import ChargingWindow, WindowError

PLATFORMS = [Platform.SWITCH, Platform.SENSOR, Platform.BUTTON, Platform.NUMBER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type SunnyPortalConfigEntry = ConfigEntry[SunnyPortalCoordinator]

_DAYS = vol.All(
    cv.ensure_list,
    [vol.In([*WEEKDAYS, *(d[:3] for d in WEEKDAYS), *(d.lower() for d in WEEKDAYS), *(d[:3].lower() for d in WEEKDAYS), "daily"])],
)


def _time(value: Any) -> str:
    """A time as text. YAML reads an unquoted 22:00 as the number 1320 (minutes) and 22:00:00 as 79200 (seconds):
    write those back as 22:00. Other numbers can't come from a time."""
    if isinstance(value, int) and not isinstance(value, bool):
        minutes = value if 60 <= value <= 24 * 60 else value // 60 if 3600 <= value <= 24 * 3600 else None
        if minutes is None:
            raise vol.Invalid(f"invalid time '{value}', expected HH:MM in quotes")
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return cv.string(value)


_WINDOW = vol.Schema(
    {
        vol.Required("start"): _time,
        vol.Required("end"): _time,
        vol.Optional("power"): vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0))),
        vol.Optional("days"): _DAYS,
    }
)
SET_WINDOWS_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Required("windows"): vol.All(cv.ensure_list, [_WINDOW]),
    }
)
ADD_WINDOW_SCHEMA = _WINDOW.extend({vol.Optional("config_entry_id"): cv.string})
ENTRY_ONLY_SCHEMA = vol.Schema({vol.Optional("config_entry_id"): cv.string})
TONIGHT_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Optional("power"): vol.All(vol.Coerce(int), vol.Range(min=0)),
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    # here and not per entry, so the actions also exist while Sunny Portal is down at startup
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SunnyPortalConfigEntry) -> bool:
    client = SunnyPortalClient(entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    coordinator = SunnyPortalCoordinator(hass, entry, client)
    try:
        await coordinator.async_load()
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        # setup is retried with a new client and coordinator: stop this one's timer and close its connection
        coordinator.async_shutdown_cleanup()
        await client.close()
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: SunnyPortalConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SunnyPortalConfigEntry) -> bool:
    coordinator = entry.runtime_data
    coordinator.async_shutdown_cleanup()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await coordinator.client.close()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SunnyPortalConfigEntry) -> None:
    """Delete the stored night and charging power. Windows still in Sunny Portal stay there: press Cancel tonight first."""
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> SunnyPortalCoordinator:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("Sunny Portal Battery isn't ready: it isn't set up, or Sunny Portal can't be reached")
    wanted = call.data.get("config_entry_id")
    if wanted:
        entries = [e for e in entries if e.entry_id == wanted]
    if len(entries) != 1:
        raise HomeAssistantError("Specify config_entry_id: no single Sunny Portal Battery entry matches")
    return entries[0].runtime_data


def _build(coordinator: SunnyPortalCoordinator, data: dict) -> ChargingWindow:
    max_power = coordinator.data.max_charging_power if coordinator.data else None
    try:
        return ChargingWindow.build(data["start"], data["end"], data.get("power"), data.get("days"), max_power)
    except WindowError as err:
        raise HomeAssistantError(str(err)) from err


def _register_services(hass: HomeAssistant) -> None:
    async def set_windows(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        await coordinator.async_set_windows([_build(coordinator, w) for w in call.data["windows"]])

    async def add_window(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        await coordinator.async_add_window(_build(coordinator, call.data))

    async def clear_windows(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_clear()

    async def charge_tonight(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        await coordinator.async_tonight(call.data.get("power", coordinator.night_power))

    async def hold_tonight(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_tonight(0)

    async def cancel_tonight(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_cancel_tonight()

    async def hold_today(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_hold_today()

    async def cancel_today(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_cancel_today()

    hass.services.async_register(DOMAIN, "set_windows", set_windows, schema=SET_WINDOWS_SCHEMA)
    hass.services.async_register(DOMAIN, "add_window", add_window, schema=ADD_WINDOW_SCHEMA)
    hass.services.async_register(DOMAIN, "clear_windows", clear_windows, schema=ENTRY_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, "charge_tonight", charge_tonight, schema=TONIGHT_SCHEMA)
    hass.services.async_register(DOMAIN, "hold_tonight", hold_tonight, schema=ENTRY_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, "cancel_tonight", cancel_tonight, schema=ENTRY_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, "hold_today", hold_today, schema=ENTRY_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, "cancel_today", cancel_today, schema=ENTRY_ONLY_SCHEMA)
