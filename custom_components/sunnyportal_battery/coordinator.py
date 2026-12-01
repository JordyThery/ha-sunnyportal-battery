"""Coordinator: polls the battery configuration and handles one-night windows."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SunnyPortalAuthError, SunnyPortalClient, SunnyPortalError
from .const import (
    CONF_NIGHT_END,
    CONF_NIGHT_POWER,
    CONF_NIGHT_START,
    CONF_PLANT_ID,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_POWER,
    DEFAULT_NIGHT_START,
    DEFAULT_SCAN_INTERVAL_MIN,
    DOMAIN,
    STORAGE_VERSION,
)
from .model import (
    BatteryConfig,
    ChargingWindow,
    WindowError,
    next_window_end,
    next_window_weekday,
)

_LOGGER = logging.getLogger(__name__)


class SunnyPortalCoordinator(DataUpdateCoordinator[BatteryConfig]):
    """Keeps the battery configuration in sync and runs one-night windows."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SunnyPortalClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=DEFAULT_SCAN_INTERVAL_MIN),
        )
        self.client = client
        self.plant_id: str = entry.data[CONF_PLANT_ID]
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._stored: dict[str, Any] = {}
        self._unsub_cleanup = None

    # ---------- settings ----------

    @property
    def night_start(self) -> str:
        return self.config_entry.options.get(CONF_NIGHT_START, DEFAULT_NIGHT_START)

    @property
    def night_end(self) -> str:
        return self.config_entry.options.get(CONF_NIGHT_END, DEFAULT_NIGHT_END)

    @property
    def night_power(self) -> int:
        return int(
            self._stored.get("night_power", self.config_entry.options.get(CONF_NIGHT_POWER, DEFAULT_NIGHT_POWER))
        )

    async def async_set_night_power(self, value: int) -> None:
        self._stored["night_power"] = int(value)
        await self._store.async_save(self._stored)
        self.async_update_listeners()

    @property
    def pending(self) -> dict[str, Any] | None:
        """The one-night window this integration added and will remove, if any."""
        return self._stored.get("pending")

    # ---------- lifecycle ----------

    async def async_load(self) -> None:
        self._stored = await self._store.async_load() or {}
        pending = self.pending
        if pending:
            self._schedule_cleanup(dt_util.parse_datetime(pending["remove_at"]))

    @callback
    def async_shutdown_cleanup(self) -> None:
        if self._unsub_cleanup:
            self._unsub_cleanup()
            self._unsub_cleanup = None

    async def _async_update_data(self) -> BatteryConfig:
        try:
            return await self.client.get_battery_config(self.plant_id)
        except SunnyPortalAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (SunnyPortalError, OSError) as err:
            raise UpdateFailed(str(err)) from err

    # ---------- writes ----------

    async def _write(self, *, active: bool, windows: list[ChargingWindow]) -> None:
        try:
            current = await self.client.get_battery_config(self.plant_id)
            new = await self.client.set_battery_windows(self.plant_id, active=active, windows=windows, current=current)
        except WindowError as err:
            raise HomeAssistantError(str(err)) from err
        except SunnyPortalError as err:
            raise HomeAssistantError(f"Sunny Portal: {err}") from err
        self.async_set_updated_data(new)

    async def async_set_windows(self, windows: list[ChargingWindow], active: bool = True) -> None:
        await self._write(active=active and bool(windows), windows=windows)

    async def async_add_window(self, window: ChargingWindow) -> None:
        current = await self.client.get_battery_config(self.plant_id)
        windows = [w for w in current.windows if not w.same_slot(window)] + [window]
        await self._write(active=True, windows=windows)

    async def async_set_active(self, active: bool) -> None:
        current = await self.client.get_battery_config(self.plant_id)
        if active and not current.windows:
            raise HomeAssistantError("No charging windows are set; add one first")
        await self._write(active=active, windows=current.windows)

    async def async_clear(self) -> None:
        await self._write(active=False, windows=[])
        await self._set_pending(None)

    # ---------- one-night windows ----------

    async def async_tonight(self, power: int | None) -> None:
        """Add a window for the coming night only; it is removed again after it ends."""
        if self.pending:
            await self.async_cancel_tonight()
        now = dt_util.now()
        day = next_window_weekday(now, self.night_end)
        try:
            max_power = self.data.max_charging_power if self.data else None
            window = ChargingWindow.build(self.night_start, self.night_end, power, [day], max_power)
        except WindowError as err:
            raise HomeAssistantError(str(err)) from err
        current = await self.client.get_battery_config(self.plant_id)
        if any(w.same_slot(window) for w in current.windows):
            raise HomeAssistantError(
                f"A window {window.start}-{window.end} on {day} already exists in Sunny Portal; "
                "it was not created by this button, so it is left alone"
            )
        was_active = current.is_active
        await self._write(active=True, windows=current.windows + [window])
        remove_at = next_window_end(now, self.night_end) + timedelta(minutes=1)
        await self._set_pending(
            {"window": window.to_api(), "remove_at": remove_at.isoformat(), "was_active": was_active}
        )
        self._schedule_cleanup(remove_at)

    async def async_cancel_tonight(self) -> None:
        pending = self.pending
        if not pending:
            return
        target = ChargingWindow.from_api(pending["window"])
        current = await self.client.get_battery_config(self.plant_id)
        remaining = [w for w in current.windows if not (w.same_slot(target) and w.power == target.power)]
        active = bool(pending.get("was_active")) and bool(remaining)
        await self._write(active=active, windows=remaining)
        await self._set_pending(None)

    async def _set_pending(self, value: dict[str, Any] | None) -> None:
        if value is None:
            self._stored.pop("pending", None)
            self.async_shutdown_cleanup()
        else:
            self._stored["pending"] = value
        await self._store.async_save(self._stored)
        self.async_update_listeners()

    @callback
    def _schedule_cleanup(self, when: datetime | None) -> None:
        self.async_shutdown_cleanup()
        if when is None:
            return
        when = max(when, dt_util.now() + timedelta(seconds=30))

        async def _run(_now: datetime) -> None:
            self._unsub_cleanup = None
            try:
                await self.async_cancel_tonight()
            except HomeAssistantError as err:
                _LOGGER.warning("Could not remove tonight's charging window, retrying in 10 min: %s", err)
                self._schedule_cleanup(dt_util.now() + timedelta(minutes=10))

        self._unsub_cleanup = async_track_point_in_time(self.hass, _run, when)
