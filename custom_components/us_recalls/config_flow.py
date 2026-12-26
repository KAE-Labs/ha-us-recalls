"""Set up US Recalls and its watchlist."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CATEGORY_ANY,
    CONF_BRAND,
    CONF_CATEGORY,
    CONF_PRODUCT,
    DOMAIN,
    SUBENTRY_WATCH,
)
from .matching import Item
from .models import Category

WATCH_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_BRAND): TextSelector(),
        vol.Optional(CONF_PRODUCT): TextSelector(),
        vol.Required(CONF_CATEGORY, default=CATEGORY_ANY): SelectSelector(
            SelectSelectorConfig(
                options=[CATEGORY_ANY, *(category.value for category in Category)],
                translation_key="category",
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
    }
)


class USRecallsConfigFlow(ConfigFlow, domain=DOMAIN):
    """There is nothing to configure: no account, no key."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm the setup."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="US Recalls", data={})

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Watched products are subentries."""
        return {SUBENTRY_WATCH: WatchFlow}


class WatchFlow(ConfigSubentryFlow):
    """Add or change a watched product."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a product."""
        return self._handle("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a product."""
        return self._handle("reconfigure", user_input)

    def _handle(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        reconfiguring = step_id == "reconfigure"
        current = self._get_reconfigure_subentry() if reconfiguring else None
        if user_input is not None:
            data = {
                CONF_BRAND: user_input.get(CONF_BRAND, "").strip(),
                CONF_PRODUCT: user_input.get(CONF_PRODUCT, "").strip(),
                CONF_CATEGORY: user_input[CONF_CATEGORY],
            }
            item = Item.from_watch("", data[CONF_BRAND], data[CONF_PRODUCT], None)
            if not (item.brands or item.codes or item.words):
                errors["base"] = "nothing_to_match"
            else:
                title = f"{data[CONF_BRAND]} {data[CONF_PRODUCT]}".strip()
                if current:
                    return self.async_update_and_abort(
                        self._get_entry(), current, title=title, data=data
                    )
                return self.async_create_entry(title=title, data=data)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                WATCH_SCHEMA, user_input or (current.data if current else {})
            ),
            errors=errors,
        )
