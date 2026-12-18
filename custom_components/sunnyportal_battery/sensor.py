"""Sensors: the configured charging windows and tonight's one-night window."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import SunnyPortalEntity
from .model import ChargingWindow


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities([ChargingWindowsSensor(coordinator), TonightSensor(coordinator)])


class ChargingWindowsSensor(SunnyPortalEntity, SensorEntity):
    """State: number of windows. Attributes: the windows themselves."""

    _attr_icon = "mdi:calendar-clock"
    _attr_native_unit_of_measurement = "windows"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "charging_windows")

    @property
    def native_value(self) -> int | None:
        return len(self.coordinator.data.windows) if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not data:
            return {}
        return {
            "active": data.is_active,
            "max_charging_power": data.max_charging_power,
            "windows": [
                {"start": w.start, "end": w.end, "power": w.power, "days": w.days, "summary": w.describe()}
                for w in data.windows
            ],
        }


class TonightSensor(SunnyPortalEntity, SensorEntity):
    """What the one-night buttons scheduled: off, charge or hold."""

    _attr_icon = "mdi:weather-night"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "charge", "hold"]

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "tonight")

    @property
    def available(self) -> bool:
        # tonight's plan is kept in Home Assistant: it stays readable when one Sunny Portal read fails
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.tonight_state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pending = self.coordinator.pending
        windows = self.coordinator.pending_windows
        if not pending or not windows:
            return {"night_start": self.coordinator.night_start, "night_end": self.coordinator.night_end}
        first, last = windows[0], windows[-1]
        return {
            "start": first.start,
            "end": last.end,
            "power": first.power,
            "day": first.days[0] if first.days else None,
            "window": ChargingWindow(first.start, last.end, first.power, first.days).describe(),
            "blocks": [w.describe() for w in windows],
            "removed_at": pending["remove_at"],  # when the windows will be removed (name kept for existing automations)
            "confirmed": pending.get("confirmed") is not False,
        }
