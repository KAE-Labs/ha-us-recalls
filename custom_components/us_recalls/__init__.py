"""US Recalls: tells you when something you own is recalled."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, LOGGER
from .coordinator import STORAGE_VERSION, RecallCoordinator, USRecallsConfigEntry

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
RECALL_SCHEMA = vol.Schema({vol.Required("recall_id"): cv.string})
RELEVANT_CHANGES = {
    "disabled_by", "entry_type", "manufacturer", "model", "model_id", "name", "name_by_user",
}  # fmt: skip


def _coordinator(hass: HomeAssistant) -> RecallCoordinator:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""

    async def dismiss(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        recall_id = call.data["recall_id"]
        keys = [m.key for m in coordinator.data.matches if m.recall_id == recall_id]
        if not keys:
            raise _unknown_recall(recall_id)
        await coordinator.async_dismiss(keys)

    async def restore(call: ServiceCall) -> None:
        recall_id = call.data["recall_id"]
        if not await _coordinator(hass).async_restore(recall_id):
            raise _unknown_recall(recall_id)

    async def get_matches(call: ServiceCall) -> ServiceResponse:
        return {"matches": [match.as_dict() for match in _coordinator(hass).data.matches]}

    hass.services.async_register(DOMAIN, "dismiss", dismiss, RECALL_SCHEMA)
    hass.services.async_register(DOMAIN, "restore", restore, RECALL_SCHEMA)
    hass.services.async_register(
        DOMAIN, "get_matches", get_matches, supports_response=SupportsResponse.ONLY
    )
    return True


def _unknown_recall(recall_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_recall",
        translation_placeholders={"recall_id": recall_id},
    )


async def async_setup_entry(hass: HomeAssistant, entry: USRecallsConfigEntry) -> bool:
    """Show the last known matches now, download once Home Assistant is up."""
    coordinator = RecallCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    recheck = Debouncer(
        hass,
        LOGGER,
        cooldown=10,
        immediate=False,
        function=coordinator.async_recheck,
        background=True,
    )
    entry.async_on_unload(recheck.async_shutdown)

    @callback
    def device_changed(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] != "update" or RELEVANT_CHANGES & data["changes"].keys():
            recheck.async_schedule_call()

    async def watchlist_changed(hass: HomeAssistant, entry: USRecallsConfigEntry) -> None:
        await coordinator.async_recheck()

    async def first_refresh(hass: HomeAssistant) -> None:
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), "us_recalls first refresh"
        )

    entry.async_on_unload(hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, device_changed))
    entry.async_on_unload(entry.add_update_listener(watchlist_changed))
    entry.async_on_unload(async_at_started(hass, first_refresh))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: USRecallsConfigEntry) -> bool:
    """Unload the entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: USRecallsConfigEntry) -> None:
    """Forget dismissals and matches."""
    await Store(hass, STORAGE_VERSION, DOMAIN).async_remove()
