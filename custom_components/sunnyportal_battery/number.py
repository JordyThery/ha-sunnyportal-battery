"""Number: charging power used by the 'charge tonight' button."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import SunnyPortalEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([NightPowerNumber(entry.runtime_data)])


class NightPowerNumber(SunnyPortalEntity, NumberEntity):
    _attr_icon = "mdi:flash"
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_min_value = 100
    _attr_native_step = 100
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "night_power")

    @property
    def native_max_value(self) -> float:
        data = self.coordinator.data
        return float(data.max_charging_power) if data and data.max_charging_power else 15000.0

    @property
    def native_value(self) -> float:
        return float(self.coordinator.night_power)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_night_power(int(value))
