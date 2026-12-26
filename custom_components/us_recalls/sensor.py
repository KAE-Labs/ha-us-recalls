"""Counts of matching recalls."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MAX_LISTED
from .coordinator import RecallCoordinator, USRecallsConfigEntry
from .entity import RecallEntity
from .models import Level

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: USRecallsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            MatchCount(coordinator, Level.LIKELY),
            MatchCount(coordinator, Level.POSSIBLE),
            LastChecked(coordinator, "last_checked"),
        ]
    )


class MatchCount(RecallEntity, SensorEntity):
    """How many recalls match at one level."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"recalls"})

    def __init__(self, coordinator: RecallCoordinator, level: Level) -> None:
        """Remember the level."""
        super().__init__(coordinator, f"{level.value}_matches")
        self._level = level

    @property
    def native_value(self) -> int:
        """Return the count."""
        return len(self.coordinator.data.at_level(self._level))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the newest recalls."""
        matches = self.coordinator.data.at_level(self._level)
        return {"recalls": [match.as_dict() for match in matches[:MAX_LISTED]]}


class LastChecked(RecallEntity, SensorEntity):
    """When the slowest source last answered."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        """Return the oldest successful check."""
        return self.coordinator.data.last_checked

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show each source."""
        return dict(self.coordinator.data.sources)
