"""Shared entity base."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import RecallCoordinator


class RecallEntity(CoordinatorEntity[RecallCoordinator]):
    """An entity of the US Recalls service."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RecallCoordinator, key: str) -> None:
        """Name the entity after its translation key."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
            entry_type=DeviceEntryType.SERVICE,
            name="US Recalls",
        )
