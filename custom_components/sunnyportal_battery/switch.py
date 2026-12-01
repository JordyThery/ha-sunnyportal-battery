"""Switch: time-controlled battery charging on/off (keeps the windows)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import SunnyPortalEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([TimeControlledChargingSwitch(entry.runtime_data)])


class TimeControlledChargingSwitch(SunnyPortalEntity, SwitchEntity):
    _attr_icon = "mdi:battery-clock"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "time_controlled_charging")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.is_active if self.coordinator.data else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_active(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_active(False)
