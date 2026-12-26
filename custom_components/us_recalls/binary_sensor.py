"""The "is anything I own recalled" sensor."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import USRecallsConfigEntry
from .entity import RecallEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: USRecallsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor."""
    async_add_entities([RecallActive(entry.runtime_data, "recall_active")])


class RecallActive(RecallEntity, BinarySensorEntity):
    """On when there is a likely match, unknown when we cannot be sure."""

    _attr_device_class = BinarySensorDeviceClass.SAFETY

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.coordinator.data.recall_active
