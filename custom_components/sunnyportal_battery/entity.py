"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_PLANT_NAME, DOMAIN
from .coordinator import SunnyPortalCoordinator


class SunnyPortalEntity(CoordinatorEntity[SunnyPortalCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: SunnyPortalCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.plant_id}_{key}"
        self._attr_translation_key = key
        name = coordinator.config_entry.data.get(CONF_PLANT_NAME) or coordinator.plant_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.plant_id)},
            name=f"Sunny Portal {name}",
            manufacturer="SMA",
            model="Sunny Home Manager 2.0 battery charging",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"https://ennexos.sunnyportal.com/{coordinator.plant_id}/configuration/view-autonomous-energy-management-configuration",
        )

    @property
    def available(self) -> bool:
        # One failed 15-minute read shouldn't make the buttons and the number disappear: they read Sunny Portal
        # themselves when used. Entities that show Sunny Portal's values need at least one successful read.
        return self.coordinator.data is not None
