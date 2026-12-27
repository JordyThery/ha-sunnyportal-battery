"""Coordinator: polls the battery configuration and handles one-night windows."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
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
    CONF_DAY_END,
    CONF_DAY_START,
    CONF_NIGHT_END,
    CONF_NIGHT_POWER,
    CONF_NIGHT_START,
    CONF_PLANT_ID,
    DEFAULT_DAY_END,
    DEFAULT_DAY_START,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_POWER,
    DEFAULT_NIGHT_START,
    DEFAULT_SCAN_INTERVAL_MIN,
    DOMAIN,
    KIND_DAY,
    KIND_NIGHT,
    MAX_TIMEFRAMES,
    STORAGE_VERSION,
)
from .model import (
    BatteryConfig,
    ChargingWindow,
    WindowError,
    next_window_day,
    next_window_end,
    next_window_weekday,
    parting_window,
)

_LOGGER = logging.getLogger(__name__)
_READ_RETRY_DELAY = 3  # seconds
_OFF_DELAY = timedelta(minutes=5)  # how long the Home Manager gets to pick up a change before the feature goes off
_RETRY = timedelta(minutes=10)
_LATE_SAVE = timedelta(minutes=30)  # how long a write that seemed to fail can still turn up in Sunny Portal


def windows_of(night: dict[str, Any] | None) -> list[ChargingWindow]:
    """The windows of a stored night; also reads the single window stored by 0.1.x."""
    if not night:
        return []
    raw = night.get("windows") or ([night["window"]] if night.get("window") else [])
    return [ChargingWindow.from_api(w) for w in raw]


def _kind_of(night: dict[str, Any]) -> str:
    return night.get("kind", KIND_NIGHT)


def _nights(night: dict[str, Any] | None) -> Iterator[dict[str, Any]]:
    """A stored night, then the ones it was to replace while its own write isn't confirmed."""
    while night:
        yield night
        night = night.get("previous")


def _has_all(windows: list[ChargingWindow], wanted: list[ChargingWindow]) -> bool:
    return all(any(w.same_slot(t) and w.power == t.power for w in windows) for t in wanted)


def _comparable(windows: list[ChargingWindow]) -> list[tuple]:
    """The windows in a fixed order. Nominal power is None, which can't be sorted between numbers."""
    return sorted((w.start, w.end, tuple(w.days), w.power is None, w.power or 0) for w in windows)


def _is_late(night: dict[str, Any]) -> bool:
    """Long enough after the write that windows that aren't in Sunny Portal won't turn up anymore."""
    written = dt_util.parse_datetime(night.get("written_at", "1970-01-01T00:00:00+00:00"))
    return dt_util.utcnow() - written > _LATE_SAVE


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
        self._unsub_off = None
        self._stopped = False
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

    @property
    def day_start(self) -> str:
        return self.config_entry.options.get(CONF_DAY_START, DEFAULT_DAY_START)

    @property
    def day_end(self) -> str:
        return self.config_entry.options.get(CONF_DAY_END, DEFAULT_DAY_END)

    async def async_set_night_power(self, value: int) -> None:
        self._stored["night_power"] = int(value)
        await self._store.async_save(self._stored)
        self.async_update_listeners()

    @property
    def pending(self) -> dict[str, Any] | None:
        """The one-time windows (a night, or today's daytime hold) this integration added and will remove, if any.

        Everything below calls this plan the night; its "kind" tells which of the two it is."""
        return self._stored.get("pending")

    @property
    def pending_windows(self) -> list[ChargingWindow]:
        """The windows of the last night that was set ."""
        return windows_of(self.pending)

    @property
    def plan(self) -> dict[str, Any] | None:
        """The plan to show: the last one known to be in Sunny Portal. While a change isn't confirmed, that is the
        night it replaces, if there is one."""
        return next((night for night in _nights(self.pending) if night.get("confirmed") is not False), self.pending)

    def plan_of(self, kind: str) -> dict[str, Any] | None:
        """The plan to show, if it is of this kind."""
        plan = self.plan
        return plan if plan and _kind_of(plan) == kind else None

    def state_of(self, kind: str) -> str:
        """off, charge or hold: what is in effect (a plan not yet confirmed in Sunny Portal counts as off)."""
        night = self.plan_of(kind) or {}
        windows = windows_of(night)
        if not windows or night.get("confirmed") is False:
            return "off"
        if self.data is not None and not self.data.is_active:
            return "off"  # time-controlled charging was switched off: the plan's windows do nothing
        return "hold" if windows[0].power == 0 else "charge"

    # ---------- lifecycle ----------

    async def async_load(self) -> None:
        self._stored = await self._store.async_load() or {}
        pending = self.pending
        if pending:
            self._schedule_cleanup(dt_util.parse_datetime(pending["remove_at"]))
        if self._parting:
            self._schedule_off(dt_util.parse_datetime(self._parting["off_at"]))

    @callback
    def async_stop_timers(self) -> None:
        """For an unload: what is stored continues at the next setup."""
        self._stopped = True
        self.async_shutdown_cleanup()
        self._cancel_off()

    @callback
    def async_shutdown_cleanup(self) -> None:
        if self._unsub_cleanup:
            self._unsub_cleanup()
            self._unsub_cleanup = None

    async def _async_update_data(self) -> BatteryConfig:
        async with self._lock:
            for attempt in (1, 2):
                try:
                    data = await self._get()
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
        when a read well after the attempt shows they never arrived. The night it was to replace then counts again."""
        pending = night = self.pending
        if not pending or pending.get("confirmed") is not False:
            return
        while night and night.get("confirmed") is False:
            if _has_all(data.windows, windows_of(night)):
                night["confirmed"] = True
                night.pop("previous", None)
                break
            if not _is_late(night):
                break  # too early to tell
            previous = night.get("previous")
            if previous:
                previous["was_active"] = night.get("was_active")  # may have changed since (switch, own window)
            night = previous
        await self._set_pending(night)
        if night and night["remove_at"] != pending["remove_at"]:
            self._schedule_cleanup(dt_util.parse_datetime(night["remove_at"]))

    # ---------- writes ----------

    async def _read(self) -> BatteryConfig:
        """Read the configuration for a change; Sunny Portal sometimes fails once (HTTP 500), so try twice."""
        for attempt in (1, 2):
            try:
                return await self._get()
            except SunnyPortalError as err:
                if attempt == 2:
                    raise HomeAssistantError(f"Sunny Portal: {err}") from err
                _LOGGER.debug("Reading Sunny Portal failed, trying again: %s", err)
                await asyncio.sleep(_READ_RETRY_DELAY)
        raise AssertionError("unreachable")

    async def _write(
        self,
        *,
        active: bool,
        windows: list[ChargingWindow],
        current: BatteryConfig | None = None,
        removed: bool = False,
    ) -> None:
        """Change the windows, or switch the feature on or off. `removed`: the Home Manager may still have windows
        that this takes away, also when the feature is off already."""
        current = current or await self._read()
        if active:
            await self._put(True, windows, current)
            await self._set_parting(None)
        elif current.is_active or removed or self._parting:
            await self._switch_off(windows, current)
        else:
            await self._put(False, windows, current)

    async def _put(self, active: bool, windows: list[ChargingWindow], current: BatteryConfig) -> None:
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
        self.async_set_updated_data(self._view(new))

    async def _read_if_written(self, active: bool, windows: list[ChargingWindow]) -> BatteryConfig | None:
        """The configuration as read now, if it already matches what we tried to write."""
        try:
            now = await self.client.get_battery_config(self.plant_id)
        except SunnyPortalError:
            return None
        return now if now.is_active == active and _comparable(now.windows) == _comparable(windows) else None

    # ---------- switching off ----------

    @property
    def _parting(self) -> dict[str, Any] | None:
        """Time-controlled charging is being switched off: the harmless window that is set until then, and the
        windows to put back when it goes off."""
        return self._stored.get("parting")

    async def _get(self) -> BatteryConfig:
        return self._view(await self.client.get_battery_config(self.plant_id))

    def _view(self, config: BatteryConfig) -> BatteryConfig:
        """The configuration as it will be once time-controlled charging is off, while it is being switched off."""
        others = self._without_parting(config)
        if others is None:
            return config
        return config.with_windows(active=False, windows=windows_of(self._parting) + others)

    def _without_parting(self, config: BatteryConfig) -> list[ChargingWindow] | None:
        """The windows besides the harmless one, or None if that one isn't set."""
        if not self._parting:
            return None
        ours = ChargingWindow.from_api(self._parting["set"])
        others = [w for w in config.windows if not _has_all([w], [ours])]
        return others if len(others) < len(config.windows) else None

    async def _switch_off(self, windows: list[ChargingWindow], current: BatteryConfig) -> None:
        """Switch time-controlled charging off in two steps, so that the Home Manager drops the windows it has:
        first only a harmless window with the feature on, then off, with `windows` (which stay set but do nothing)."""
        now = dt_util.now()
        window = parting_window(now)
        # Stored before the write, with the windows to put back: they are out of Sunny Portal until it goes off.
        await self._set_parting(
            {
                "set": window.to_api(),
                "windows": [w.to_api() for w in windows],
                "off_at": (now + _OFF_DELAY).isoformat(),
                "written_at": dt_util.utcnow().isoformat(),
                "confirmed": False,
            }
        )
        self._schedule_off(now + _OFF_DELAY)
        await self._put(True, [window], current)
        await self._set_parting({**self._parting, "confirmed": True})

    async def _finish_off(self) -> bool:
        """The second step. False if the first one may still turn up in Sunny Portal."""
        parting = self._parting
        if not parting:
            return True
        config = await self.client.get_battery_config(self.plant_id)
        others = self._without_parting(config)
        if others is None and not parting["confirmed"] and not _is_late(parting):
            return False
        if others is not None:
            await self._put(False, windows_of(parting) + others, config)
        # else: it was changed in Sunny Portal itself in the meantime, or never saved
        await self._set_parting(None)
        return True

    async def _set_parting(self, value: dict[str, Any] | None) -> None:
        if value is None:
            self._cancel_off()
            if self._stored.pop("parting", None) is None:
                return
        else:
            self._stored["parting"] = value
        await self._store.async_save(self._stored)

    @callback
    def _cancel_off(self) -> None:
        if self._unsub_off:
            self._unsub_off()
            self._unsub_off = None

    @callback
    def _schedule_off(self, when: datetime) -> None:
        self._cancel_off()
        if self._stopped:
            return

        async def _run(_now: datetime) -> None:
            self._unsub_off = None
            try:
                async with self._lock:
                    done = await self._finish_off()
            except Exception as err:  # noqa: BLE001 - any failure must lead to a retry, or the windows stay away
                _LOGGER.warning("Could not switch time-controlled charging off, retrying in 10 min: %s", err)
                done = False
            if not done and not self._unsub_off:
                self._schedule_off(dt_util.now() + _RETRY)

        self._unsub_off = async_track_point_in_time(self.hass, _run, max(when, dt_util.now() + timedelta(seconds=5)))

    def _is_ours(self, window: ChargingWindow) -> bool:
        """Added by a one-night button. Includes the nights that an unconfirmed one was to replace."""
        return any(_has_all([window], [t]) for night in _nights(self.pending) for t in windows_of(night))

    async def async_set_windows(self, windows: list[ChargingWindow], active: bool = True) -> None:
        async with self._lock:
            active = active and bool(windows)
            await self._write(active=active, windows=windows)
            if self.pending:
                if any(self._is_ours(w) for w in windows):
                    await self._update_pending(was_active=active)
                else:
                    await self._end_night()  # the night's windows were replaced: nothing left to remove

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
            await self._write(active=False, windows=[], removed=True)
            await self._end_night()

    # ---------- one-night windows ----------

    async def async_tonight(self, power: int | None) -> None:
        """Add a window for the coming night only; it is removed again after the night.

        A night that is already set is replaced in the same write, after the new one has been
        checked, so a failure leaves the old night in place.
        """
        await self._async_plan(KIND_NIGHT, self.night_start, self.night_end, power)

    async def async_hold_today(self) -> None:
        """Hold the battery (0 W) during today's daytime window only; removed again after it, like a night."""
        await self._async_plan(KIND_DAY, self.day_start, self.day_end, 0)

    async def _async_plan(self, kind: str, start: str, end: str, power: int | None) -> None:
        async with self._lock:
            now = dt_util.now()
            if kind == KIND_DAY and next_window_day(now, end).date() != now.date():
                raise HomeAssistantError(f"Today's daytime window already ended at {end}")
            other = KIND_DAY if kind == KIND_NIGHT else KIND_NIGHT
            in_use = self.plan_of(other) if self.state_of(other) != "off" else None
            # one that has ended but couldn't be removed yet doesn't count: this write takes it out
            if in_use and now < dt_util.parse_datetime(in_use["remove_at"]):
                # replacing it would end a hold or a charge that is in use, so that is the user's choice
                raise HomeAssistantError(
                    "The battery is still set for tonight. Cancel tonight first, or wait until the night has ended"
                    if other == KIND_NIGHT
                    else "The battery is still held for today. Cancel today first, or wait until the daytime window has ended"
                )
            day = next_window_weekday(now, end)
            current = await self._read()
            base = [w for w in current.windows if not self._is_ours(w)]
            max_power = current.max_charging_power
            try:
                night = ChargingWindow.build(start, end, power, [day], max_power)
            except WindowError as err:
                raise HomeAssistantError(str(err)) from err
            if len(base) >= MAX_TIMEFRAMES:
                raise HomeAssistantError(f"Sunny Portal allows at most {MAX_TIMEFRAMES} windows and they are all in use")
            if any(w.overlaps(night) for w in base):
                raise HomeAssistantError(
                    f"Sunny Portal already has a window between {night.start} and {night.end} on {day}; "
                    "it was not created by this button, so it is left alone"
                )
            windows = [night]
            remove_at = next_window_end(now, end) + timedelta(minutes=1)
            if not current.is_active:
                # Sunny Portal has one on/off switch for all windows: switching it on starts these too
                own = next((w for w in base if w.runs_between(now, remove_at)), None)
                if own:
                    raise HomeAssistantError(
                        f"Time-controlled charging is off, and your own window {own.describe()} would also start if it "
                        "were switched on now. Remove that window, or switch time-controlled charging on first"
                    )
            previous = self.pending
            was_active = previous.get("was_active") if previous else current.is_active
            if previous and previous.get("confirmed") is False and windows_of(previous) == windows:
                previous = previous.get("previous")  # the same night tried again
            # Stored before the write: if Sunny Portal saves it only after we gave up waiting, the windows
            # are still known and removed after the night (confirmed by a later read).
            await self._set_pending(
                {
                    "kind": kind,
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
                await self._after_failed_write()
                raise
            await self._update_pending(confirmed=True, previous=None)

    async def _after_failed_write(self) -> None:
        """The write failed: confirm the night if Sunny Portal has it after all.

        Otherwise the unconfirmed record stays, also when the windows aren't there now: Sunny Portal can still save
        them minutes later, and then they must be removed in the morning. A later read confirms or drops it.
        """
        try:
            now = await self._get()
        except SunnyPortalError:
            return
        if _has_all(now.windows, self.pending_windows):
            await self._update_pending(confirmed=True, previous=None)

    async def async_cancel_tonight(self) -> None:
        """Remove tonight's window, also while it is running."""
        await self._async_cancel(KIND_NIGHT)

    async def async_cancel_today(self) -> None:
        """Remove today's daytime window, also while it is running."""
        await self._async_cancel(KIND_DAY)

    async def _async_cancel(self, kind: str) -> None:
        async with self._lock:
            if not any(_kind_of(night) == kind for night in _nights(self.pending)):
                return  # nothing of this kind; never end the other one
            if _kind_of(self.pending) != kind and self.state_of(_kind_of(self.pending)) != "off":
                return  # what is in effect is the other kind
            await self._remove_night()
            await self._end_night()

    async def _remove_night(self) -> None:
        """Take the night's windows out of Sunny Portal."""
        pending = self.pending
        if not pending:
            return
        current = await self._read()
        remaining = [w for w in current.windows if not self._is_ours(w)]
        # Without windows left the feature goes off. Otherwise it goes back to what it was before the night,
        # unless someone switched it off during the night (then it stays off).
        active = bool(remaining) and current.is_active and bool(pending.get("was_active"))
        if len(remaining) < len(current.windows) or current.is_active != active:
            await self._write(active=active, windows=remaining, current=current, removed=True)
        else:
            self.async_set_updated_data(current)  # already gone from Sunny Portal: nothing to write

    async def _end_night(self) -> None:
        """Forget the night. One that Sunny Portal may still save after a failed write is kept until a later read
        settles it, so that it can't stay behind and repeat every week."""
        pending = self.pending
        if pending and pending.get("confirmed") is False and not _is_late(pending):
            await self._update_pending(previous=None)
        else:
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
        if when is None or self._stopped:
            return
        when = max(when, dt_util.now() + timedelta(seconds=30))

        async def _run(_now: datetime) -> None:
            self._unsub_cleanup = None
            try:
                async with self._lock:
                    await self._remove_night()
                    await self._set_pending(None)
            except Exception as err:  # noqa: BLE001 - any failure must lead to a retry, or the windows stay for good
                _LOGGER.warning("Could not remove the one-time charging windows, retrying in 10 min: %s", err)
                self._schedule_cleanup(dt_util.now() + timedelta(minutes=10))

        self._unsub_cleanup = async_track_point_in_time(self.hass, _run, when)
