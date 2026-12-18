"""Coordinator: polls the battery configuration and handles one-night windows."""

from __future__ import annotations

import asyncio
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
    MAX_TIMEFRAMES,
    STORAGE_VERSION,
)
from .model import (
    BatteryConfig,
    ChargingWindow,
    WindowError,
    next_window_end,
    next_window_weekday,
    night_blocks,
)

_LOGGER = logging.getLogger(__name__)
_READ_RETRY_DELAY = 3  # seconds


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
        # one change at a time: two quick presses (or a scene) must not interleave their reads and writes
        self._lock = asyncio.Lock()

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
        """The one-night windows this integration added and will remove, if any."""
        return self._stored.get("pending")

    @property
    def pending_windows(self) -> list[ChargingWindow]:
        """Tonight's windows (one-hour blocks); also reads the single window stored by 0.1.x."""
        pending = self.pending
        if not pending:
            return []
        raw = pending.get("windows") or ([pending["window"]] if pending.get("window") else [])
        return [ChargingWindow.from_api(w) for w in raw]

    @property
    def tonight_state(self) -> str:
        """off, charge or hold: what is in effect tonight (a night not yet confirmed in Sunny Portal counts as off)."""
        windows = self.pending_windows
        pending = self.pending or {}
        if not windows or pending.get("confirmed") is False:
            return "off"
        if self.data is not None and not self.data.is_active:
            return "off"  # time-controlled charging was switched off: the night's windows do nothing
        return "hold" if windows[0].power == 0 else "charge"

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
        async with self._lock:
            for attempt in (1, 2):
                try:
                    data = await self.client.get_battery_config(self.plant_id)
                    break
                except SunnyPortalAuthError as err:
                    raise ConfigEntryAuthFailed(str(err)) from err
                except (SunnyPortalError, OSError) as err:
                    if attempt == 2:
                        raise UpdateFailed(str(err)) from err
                    await asyncio.sleep(_READ_RETRY_DELAY)
            await self._confirm_pending(data)
            return data

    async def _confirm_pending(self, data: BatteryConfig) -> None:
        """A night whose write timed out: mark it confirmed once Sunny Portal shows its windows, or drop it
        when a read well after the attempt shows they never arrived."""
        pending = self.pending
        if not pending or pending.get("confirmed") is not False:
            return
        ours = self.pending_windows
        if all(any(w.same_slot(t) and w.power == t.power for w in data.windows) for t in ours):
            pending["confirmed"] = True
            await self._store.async_save(self._stored)
        elif dt_util.utcnow() - dt_util.parse_datetime(pending.get("written_at", "1970-01-01T00:00:00+00:00")) > timedelta(minutes=30):
            await self._set_pending(None)

    # ---------- writes ----------

    async def _read(self) -> BatteryConfig:
        """Read the configuration for a change; Sunny Portal sometimes fails once (HTTP 500), so try twice."""
        for attempt in (1, 2):
            try:
                return await self.client.get_battery_config(self.plant_id)
            except SunnyPortalError as err:
                if attempt == 2:
                    raise HomeAssistantError(f"Sunny Portal: {err}") from err
                _LOGGER.debug("Reading Sunny Portal failed, trying again: %s", err)
                await asyncio.sleep(_READ_RETRY_DELAY)
        raise AssertionError("unreachable")

    async def _write(self, *, active: bool, windows: list[ChargingWindow], current: BatteryConfig | None = None) -> None:
        current = current or await self._read()
        try:
            new = await self.client.set_battery_windows(self.plant_id, active=active, windows=windows, current=current)
        except WindowError as err:
            raise HomeAssistantError(str(err)) from err
        except SunnyPortalError as err:
            # Sunny Portal sometimes saves the change but still answers with an error
            # (504 Gateway Timeout). Read it back before reporting a failure.
            new = await self._read_if_written(active, windows)
            if new is None:
                raise HomeAssistantError(f"Sunny Portal: {err}") from err
            _LOGGER.info("Sunny Portal answered with an error, but the change was saved: %s", err)
        self.async_set_updated_data(new)

    async def _read_if_written(self, active: bool, windows: list[ChargingWindow]) -> BatteryConfig | None:
        """The configuration as read now, if it already matches what we tried to write."""
        try:
            now = await self.client.get_battery_config(self.plant_id)
        except SunnyPortalError:
            return None
        wanted = sorted((w.start, w.end, w.power, tuple(w.days)) for w in windows)
        stored = sorted((w.start, w.end, w.power, tuple(w.days)) for w in now.windows)
        return now if now.is_active == active and stored == wanted else None

    def _is_ours(self, window: ChargingWindow) -> bool:
        return any(window.same_slot(t) and window.power == t.power for t in self.pending_windows)

    async def async_set_windows(self, windows: list[ChargingWindow], active: bool = True) -> None:
        async with self._lock:
            active = active and bool(windows)
            await self._write(active=active, windows=windows)
            if self.pending:
                if any(self._is_ours(w) for w in windows):
                    await self._update_pending(was_active=active)
                else:
                    await self._set_pending(None)  # the night's windows were replaced: nothing left to remove

    async def async_add_window(self, window: ChargingWindow) -> None:
        async with self._lock:
            current = await self._read()
            windows = [w for w in current.windows if not w.same_slot(window)] + [window]
            await self._write(active=True, windows=windows, current=current)
            if self.pending:
                await self._update_pending(was_active=True)  # an own window: keep the feature on after the night

    async def async_set_active(self, active: bool) -> None:
        async with self._lock:
            current = await self._read()
            if active and not current.windows:
                raise HomeAssistantError("No charging windows are set; add one first")
            await self._write(active=active, windows=current.windows, current=current)
            if self.pending:
                await self._update_pending(was_active=active)  # the user's choice also holds after the night

    async def async_clear(self) -> None:
        async with self._lock:
            await self._write(active=False, windows=[])
            await self._set_pending(None)

    # ---------- one-night windows ----------

    async def async_tonight(self, power: int | None) -> None:
        """Add windows for the coming night only; they are removed again after the night.

        The night is split into one-hour blocks: the Home Manager finishes a block it has
        started but drops blocks that haven't started, so Cancel tonight takes effect at the
        next full hour instead of at the end of the night.

        A night that is already set is replaced in the same write, after the new one has been
        checked, so a failure leaves the old night in place.
        """
        async with self._lock:
            now = dt_util.now()
            day = next_window_weekday(now, self.night_end)
            current = await self._read()
            base = [w for w in current.windows if not self._is_ours(w)]
            max_power = current.max_charging_power
            try:
                night = ChargingWindow.build(self.night_start, self.night_end, power, [day], max_power)
                blocks = night_blocks(night.start, night.end, MAX_TIMEFRAMES - len(base))
            except WindowError as err:
                raise HomeAssistantError(str(err)) from err
            if any(w.overlaps(night) for w in base):
                raise HomeAssistantError(
                    f"Sunny Portal already has a window between {night.start} and {night.end} on {day}; "
                    "it was not created by this button, so it is left alone"
                )
            windows = [ChargingWindow(start, end, night.power, [day]) for start, end in blocks]
            previous = self.pending
            was_active = previous.get("was_active") if previous else current.is_active
            remove_at = next_window_end(now, self.night_end) + timedelta(minutes=1)
            # Stored before the write: if Sunny Portal saves it only after we gave up waiting, the windows
            # are still known and removed after the night (confirmed by a later read).
            await self._set_pending(
                {
                    "windows": [w.to_api() for w in windows],
                    "remove_at": remove_at.isoformat(),
                    "was_active": bool(was_active),
                    "confirmed": False,
                    "written_at": dt_util.utcnow().isoformat(),
                    "previous": previous,
                }
            )
            self._schedule_cleanup(remove_at)
            try:
                await self._write(active=True, windows=base + windows, current=current)
            except HomeAssistantError:
                await self._after_failed_write(previous)
                raise
            await self._update_pending(confirmed=True, previous=None)

    async def _after_failed_write(self, previous: dict[str, Any] | None) -> None:
        """The write failed: check what Sunny Portal has now and keep the record that matches it."""
        try:
            now = await self.client.get_battery_config(self.plant_id)
        except SunnyPortalError:
            return  # unknown: keep the unconfirmed record; a later read confirms or drops it
        if all(any(w.same_slot(t) and w.power == t.power for w in now.windows) for t in self.pending_windows):
            await self._update_pending(confirmed=True, previous=None)
            return
        # not there: the earlier night (if any) is still in place
        if previous:
            self._stored["pending"] = previous
            await self._store.async_save(self._stored)
            self._schedule_cleanup(dt_util.parse_datetime(previous["remove_at"]))
            self.async_update_listeners()
        else:
            await self._set_pending(None)

    async def async_cancel_tonight(self) -> None:
        """Remove tonight's windows. A block that is already running still runs to its end."""
        async with self._lock:
            await self._cancel_tonight()

    async def _cancel_tonight(self) -> None:
        pending = self.pending
        if not pending:
            return
        current = await self._read()
        remaining = [w for w in current.windows if not self._is_ours(w)]
        # an earlier night replaced in a write that may not have landed: remove its windows too
        prev = [ChargingWindow.from_api(w) for w in (pending.get("previous") or {}).get("windows", [])]
        remaining = [w for w in remaining if not any(w.same_slot(t) and w.power == t.power for t in prev)]
        # Without windows left the feature goes off. Otherwise it goes back to what it was before the night,
        # unless someone switched it off during the night (then it stays off).
        active = bool(remaining) and current.is_active and bool(pending.get("was_active"))
        if len(remaining) < len(current.windows) or current.is_active != active:
            await self._write(active=active, windows=remaining, current=current)
        else:
            self.async_set_updated_data(current)  # already gone from Sunny Portal: nothing to write
        await self._set_pending(None)

    async def _update_pending(self, **changes: Any) -> None:
        if not self.pending:
            return
        self._stored["pending"].update(changes)
        if self._stored["pending"].get("previous") is None:
            self._stored["pending"].pop("previous", None)
        await self._store.async_save(self._stored)
        self.async_update_listeners()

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
            except Exception as err:  # noqa: BLE001 - any failure must lead to a retry, or the windows stay for good
                _LOGGER.warning("Could not remove tonight's charging window, retrying in 10 min: %s", err)
                self._schedule_cleanup(dt_util.now() + timedelta(minutes=10))

        self._unsub_cleanup = async_track_point_in_time(self.hass, _run, when)
