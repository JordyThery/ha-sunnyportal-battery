"""Sensors: the configured charging windows and tonight's one-time windows."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import KIND_DAY, KIND_NIGHT
from .coordinator import windows_of
from .entity import SunnyPortalEntity
from .model import ChargingWindow


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities([ChargingWindowsSensor(coordinator), TonightSensor(coordinator), TodaySensor(coordinator)])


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


class PlanSensor(SunnyPortalEntity, SensorEntity):
    """What a one-time button scheduled, for the night or for today's daytime window: off, charge or hold."""

    _attr_device_class = SensorDeviceClass.ENUM
    _kind: str

    @property
    def available(self) -> bool:
        # the plan is kept in Home Assistant: it stays readable when one Sunny Portal read fails
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.state_of(self._kind)

    def _configured(self) -> dict[str, Any]:
        raise NotImplementedError

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        plan = self.coordinator.plan_of(self._kind)
        windows = windows_of(plan)
        if not plan or not windows:
            return self._configured()
        first, last = windows[0], windows[-1]
        return {
            "start": first.start,
            "end": last.end,
            "power": first.power,
            "day": first.days[0] if first.days else None,
            "window": ChargingWindow(first.start, last.end, first.power, first.days).describe(),
            "blocks": [w.describe() for w in windows],
            "removed_at": plan["remove_at"],  # when the windows will be removed (name kept for existing automations)
            "confirmed": plan.get("confirmed") is not False,
        }


class TonightSensor(PlanSensor):
    """The coming night."""

    _attr_icon = "mdi:weather-night"
    _kind = KIND_NIGHT

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "tonight")
        self._attr_options = ["off", "charge", "hold"]

    def _configured(self) -> dict[str, Any]:
        return {"night_start": self.coordinator.night_start, "night_end": self.coordinator.night_end}


class TodaySensor(PlanSensor):
    """Today's daytime window."""

    _attr_icon = "mdi:weather-sunny"
    _kind = KIND_DAY

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "today")
        self._attr_options = ["off", "hold"]

    def _configured(self) -> dict[str, Any]:
        return {"day_start": self.coordinator.day_start, "day_end": self.coordinator.day_end}
