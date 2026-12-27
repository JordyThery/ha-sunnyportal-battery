"""Buttons: charge tonight, hold tonight, cancel tonight, hold today, cancel today, clear all windows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import SunnyPortalCoordinator
from .entity import SunnyPortalEntity


@dataclass(frozen=True, kw_only=True)
class SPButtonDescription(ButtonEntityDescription):
    press: Callable[[SunnyPortalCoordinator], Awaitable[None]]


BUTTONS = (
    SPButtonDescription(
        key="charge_tonight", icon="mdi:battery-charging-high", press=lambda c: c.async_tonight(c.night_power)
    ),
    SPButtonDescription(key="hold_tonight", icon="mdi:battery-lock", press=lambda c: c.async_tonight(0)),
    SPButtonDescription(key="cancel_tonight", icon="mdi:battery-sync", press=lambda c: c.async_cancel_tonight()),
    SPButtonDescription(key="hold_today", icon="mdi:battery-lock", press=lambda c: c.async_hold_today()),
    SPButtonDescription(key="cancel_today", icon="mdi:battery-sync", press=lambda c: c.async_cancel_today()),
    SPButtonDescription(key="clear_windows", icon="mdi:calendar-remove", press=lambda c: c.async_clear()),
)


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    async_add_entities(SPButton(coordinator, d) for d in BUTTONS)


class SPButton(SunnyPortalEntity, ButtonEntity):
    entity_description: SPButtonDescription

    def __init__(self, coordinator: SunnyPortalCoordinator, description: SPButtonDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        await self.entity_description.press(self.coordinator)
