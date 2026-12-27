"""Pure data helpers for battery charging time windows (no Home Assistant imports)."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from .const import MAX_TIMEFRAMES, WEEKDAYS

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


class WindowError(ValueError):
    """Raised for an invalid charging window."""


def normalize_time(value: str | time) -> str:
    """Return HH:MM on a 5-minute grid. Accepts 'H:MM', 'HH:MM', 'HH:MM:SS' or time()."""
    if isinstance(value, time):
        hours, minutes = value.hour, value.minute
    else:
        text = str(value).strip()
        if text.count(":") == 2:
            text = text.rsplit(":", 1)[0]
        match = _TIME_RE.match(text)
        if not match:
            raise WindowError(f"Invalid time '{value}', expected HH:MM")
        hours, minutes = int(match.group(1)), int(match.group(2))
    if hours == 24 and minutes == 0:
        return "24:00"
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise WindowError(f"Invalid time '{value}'")
    if minutes % 5:
        raise WindowError(f"Time '{value}' must be on a 5-minute step")
    return f"{hours:02d}:{minutes:02d}"


def normalize_days(days: list[str] | str | None) -> list[str]:
    """Return weekday names in Sunny Portal spelling; nothing or 'daily' means every day."""
    if not days or days == "daily" or days == ["daily"]:
        return list(WEEKDAYS)
    if isinstance(days, str):
        days = [days]
    lookup = {d.lower(): d for d in WEEKDAYS}
    lookup.update({d[:3].lower(): d for d in WEEKDAYS})
    result: list[str] = []
    for day in days:
        name = lookup.get(str(day).strip().lower())
        if not name:
            raise WindowError(f"Unknown weekday '{day}'")
        if name not in result:
            result.append(name)
    return sorted(result, key=WEEKDAYS.index)


def _api_time(value: Any) -> str:
    """Normalize a time from the API, keeping the raw text if it is not a recognizable time."""
    try:
        return normalize_time(str(value))
    except WindowError:
        return str(value)


@dataclass
class ChargingWindow:
    """One Sunny Portal battery charging time window."""

    start: str
    end: str
    power: int | None  # watts; None means the battery's nominal charging power
    days: list[str] = field(default_factory=lambda: list(WEEKDAYS))
    # the window as Sunny Portal sent it, so a write keeps any field this integration doesn't know (not compared)
    raw: dict[str, Any] | None = field(default=None, compare=False, repr=False)

    @classmethod
    def build(
        cls,
        start: str | time,
        end: str | time,
        power: int | None,
        days: list[str] | str | None = None,
        max_power: int | None = None,
    ) -> ChargingWindow:
        start_s, end_s = normalize_time(start), normalize_time(end)
        if start_s == "24:00":
            raise WindowError("Start cannot be 24:00")
        if end_s != "24:00" and end_s <= start_s:
            raise WindowError("A window cannot cross midnight; split it in two")
        if power is not None:
            power = int(power)
            if power < 0:
                raise WindowError("Charging power cannot be negative")
            if max_power is not None and power > max_power:
                raise WindowError(f"Charging power {power} W exceeds the maximum {max_power} W")
        return cls(start_s, end_s, power, normalize_days(days))

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> ChargingWindow:
        nominal = bool(data.get("isNominalChargingPower"))
        # Sunny Portal returns "01:00:00" on read but the web app writes "01:00".
        return cls(
            start=_api_time(data.get("timestampStartLocal", "")),
            end=_api_time(data.get("timestampEndLocal", "")),
            power=None if nominal else int(data.get("chargingPower") or 0),
            days=list(data.get("validDays") or []),
            raw=dict(data),
        )

    def to_api(self) -> dict[str, Any]:
        raw = self.raw or {}
        nominal_power = raw.get("chargingPower", 0) if raw.get("isNominalChargingPower") else 0
        known = {
            "isNominalChargingPower": self.power is None,
            "chargingPower": nominal_power if self.power is None else self.power,
            "timestampStartLocal": self.start,
            "timestampEndLocal": self.end,
            "validDays": list(self.days),
        }
        return {**{k: v for k, v in raw.items() if k not in known}, **known}

    def describe(self) -> str:
        days = "daily" if len(self.days) == 7 else ", ".join(d[:3] for d in self.days)
        power = "nominal" if self.power is None else f"{self.power} W"
        return f"{days} {self.start}-{self.end} @ {power}"

    def same_slot(self, other: ChargingWindow) -> bool:
        return (self.start, self.end, self.days) == (other.start, other.end, other.days)

    def overlaps(self, other: ChargingWindow) -> bool:
        """True if both windows share a weekday and their times overlap."""
        if not set(self.days) & set(other.days):
            return False
        try:
            return _minutes(self.start) < _minutes(other.end) and _minutes(other.start) < _minutes(self.end)
        except WindowError:
            return False

    def runs_between(self, begin: datetime, until: datetime) -> bool:
        """True if this window runs at any moment from `begin` up to `until` (local datetimes)."""
        try:
            start, _ = _minutes(self.start), _minutes(self.end)
        except WindowError:
            return False
        day = begin.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < until:
            starts = day.replace(hour=start // 60 % 24, minute=start % 60)
            if WEEKDAYS[day.weekday()] in self.days and starts < until and _end_on(day, self.end) > begin:
                return True
            day += timedelta(days=1)
        return False


@dataclass
class BatteryConfig:
    """The batteryManagementConfiguration block from Sunny Portal."""

    raw: dict[str, Any]

    @property
    def timeframe_block(self) -> dict[str, Any]:
        return self.raw.get("timeframeBasedBatteryCharging") or {}

    @property
    def is_active(self) -> bool:
        return bool(self.timeframe_block.get("isActive"))

    @property
    def max_charging_power(self) -> int | None:
        value = self.timeframe_block.get("maxChargingPower")
        return int(value) if value is not None else None

    @property
    def windows(self) -> list[ChargingWindow]:
        return [ChargingWindow.from_api(t) for t in self.timeframe_block.get("timeframes") or []]

    def put_body(self, *, active: bool, windows: list[ChargingWindow]) -> dict[str, Any]:
        """Body for PUT .../energymanagement/batteryConfig, keeping the other sections unchanged."""
        if len(windows) > MAX_TIMEFRAMES:
            raise WindowError(f"Sunny Portal allows at most {MAX_TIMEFRAMES} windows")
        if active and not windows:
            raise WindowError("Cannot activate time-controlled charging without a window")
        priority = dict(self.raw.get("priorityBasedBatteryCharging") or {"isActive": False})
        forecast = dict(
            self.raw.get("forecastBasedBatteryCharging")
            or {
                "isActive": False,
                "minimumStateOfCharge": 0,
                "reducedRange": False,
                "hasHybridInverterWithInitialConfiguration": False,
            }
        )
        return {
            "priorityBasedBatteryCharging": priority,
            "timeframeBasedBatteryCharging": {
                "isActive": active,
                "timeframes": [w.to_api() for w in windows],
            },
            "forecastBasedBatteryCharging": forecast,
        }


def _minutes(value: str) -> int:
    hours, minutes = (int(x) for x in normalize_time(value).split(":"))
    return hours * 60 + minutes


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def night_blocks(start: str, end: str, max_blocks: int) -> list[tuple[str, str]]:
    """Split start-end into back-to-back blocks, as short as `max_blocks` allows: 20 or 30 minutes, or whole hours.

    The Sunny Home Manager finishes a window it has started even if the window is removed,
    but drops windows that haven't started yet. Short blocks let a cancel take effect at the
    next block instead of at the end of the night. With fewer free slots the blocks get longer
    until they fit. With all 12 free: 13:00-17:00 in blocks of 20 minutes, 01:00-07:00 in blocks of 30.
    """
    first, last = _minutes(start), _minutes(end)
    if last <= first:
        raise WindowError("A window cannot cross midnight; split it in two")
    if max_blocks < 1:
        raise WindowError(f"Sunny Portal allows at most {MAX_TIMEFRAMES} windows and they are all in use")
    for step in (20, 30, *range(60, 24 * 60 + 60, 60)):
        cuts = [m for m in range(step, 24 * 60, step) if first < m < last]
        edges = [first, *cuts, last]
        if len(edges) - 1 <= max_blocks:
            return [(_clock(a), _clock(b)) for a, b in itertools.pairwise(edges)]
    return [(_clock(first), _clock(last))]


def _end_on(day: datetime, end: str) -> datetime:
    end_s = normalize_time(end)
    if end_s == "24:00":
        return (day + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    hours, minutes = (int(x) for x in end_s.split(":"))
    return day.replace(hour=hours, minute=minutes, second=0, microsecond=0)


def next_window_day(now: datetime, end: str) -> datetime:
    """Date (as a local datetime) of the next occurrence of a same-day window ending at `end`.

    Today if today's window has not ended yet (including while it is running), else tomorrow.
    For a 01:00-07:00 window: Monday 22:00 -> Tuesday, Tuesday 00:30 -> Tuesday,
    Tuesday 03:00 -> Tuesday (running), Tuesday 08:00 -> Wednesday.
    """
    if now < _end_on(now, end):
        return now
    return now + timedelta(days=1)


def next_window_weekday(now: datetime, end: str) -> str:
    return WEEKDAYS[next_window_day(now, end).weekday()]


def next_window_end(now: datetime, end: str) -> datetime:
    return _end_on(next_window_day(now, end), end)
