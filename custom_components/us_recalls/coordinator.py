"""Keep recalls up to date and compare them with the household."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from textwrap import shorten
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api import FetchError, RecallClient
from .const import (
    CATEGORY_ANY,
    CONF_BRAND,
    CONF_CATEGORY,
    CONF_PRODUCT,
    DOMAIN,
    EVENT_MATCH_FOUND,
    FAILURES_BEFORE_ISSUE,
    LOGGER,
    STALE_AFTER,
    SUBENTRY_WATCH,
    UPDATE_INTERVAL,
)
from .matching import IndexedRecall, Item, find_matches, is_current
from .models import Category, Level, Match, Recall
from .parsers import merge_fda

STORAGE_VERSION = 1
CPSC_FULL_REFRESH = timedelta(days=7)
CPSC_OVERLAP = timedelta(days=30)

type USRecallsConfigEntry = ConfigEntry[RecallCoordinator]


@dataclass(slots=True)
class Source:
    """One feed and how it has been doing."""

    name: str
    interval: timedelta
    fetch: Callable[[], Awaitable[dict[str, Recall]]]
    # The RSS feed only makes FDA news faster; missing it hides nothing for long.
    essential: bool = True
    recalls: dict[str, Recall] | None = None
    last_success: datetime | None = None
    failures: int = 0

    def is_due(self, now: datetime) -> bool:
        """Retry failures on every tick, otherwise respect the interval."""
        if self.recalls is None or self.failures or self.last_success is None:
            return True
        # A little slack, or an hourly tick arriving early skips a whole hour.
        return now - self.last_success >= self.interval - timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class RecallData:
    """What the entities show."""

    matches: tuple[Match, ...] = ()
    is_complete: bool = False
    last_checked: datetime | None = None
    sources: dict[str, datetime | None] = field(default_factory=dict)

    def at_level(self, level: Level) -> list[Match]:
        """Return the matches of one level."""
        return [match for match in self.matches if match.level is level]

    @property
    def recall_active(self) -> bool | None:
        """Never claim there is no recall when a source could not be read."""
        if self.at_level(Level.LIKELY):
            return True
        return False if self.is_complete else None


def match_issue_id(match: Match) -> str:
    """Return the repair issue id of a match."""
    return f"match_{match.key}"


def _default_remedy(match: Match) -> str:
    """Return safe advice for a notice without instructions, as FDA lists have none."""
    if match.source == "cpsc":
        return "Stop using it until you have checked the notice."
    # Stopping a prescribed medicine can be more dangerous than the recall.
    return (
        "Do not eat or use it until you have checked the notice. If it is a medicine or "
        "medical device, ask your doctor or pharmacist before you stop using it."
    )


class RecallCoordinator(DataUpdateCoordinator[RecallData]):
    """Fetch what is due every hour and re-check the household."""

    config_entry: USRecallsConfigEntry

    def __init__(self, hass: HomeAssistant, entry: USRecallsConfigEntry) -> None:
        """Set up the sources."""
        super().__init__(
            hass, LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_INTERVAL
        )
        self.data = RecallData()
        self._client = RecallClient(hass)
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, DOMAIN)
        self._dismissed: dict[str, str] = {}
        self._announced: set[str] = set()
        self._known: list[Match] = []
        self._index: dict[str, IndexedRecall] = {}
        self._cpsc_full: datetime | None = None
        self._lock = asyncio.Lock()
        self._sources = {
            "cpsc": Source("CPSC", timedelta(hours=12), self._fetch_cpsc),
            "fda": Source("FDA recalls page", timedelta(hours=12), self._client.fda_table),
            "fda_rss": Source(
                "FDA news feed", timedelta(hours=1), self._fetch_rss, essential=False
            ),
            "openfda": Source(
                "openFDA",
                timedelta(hours=24),
                lambda: self._client.openfda(dt_util.now().date()),
            ),
        }

    async def async_load(self) -> None:
        """Restore dismissals and the last known matches."""
        stored = await self._store.async_load() or {}
        self._dismissed = stored.get("dismissed", {})
        self._announced = set(stored.get("announced", []))
        self._known = [Match.from_dict(match) for match in stored.get("matches", [])]
        for key, value in stored.get("last_success", {}).items():
            if key in self._sources and value:
                self._sources[key].last_success = dt_util.parse_datetime(value)
        items = {item.key for item in self._items()}
        self._known = [match for match in self._known if match.item_key in items]
        self.data = self._snapshot()

    async def _fetch_cpsc(self) -> dict[str, Recall]:
        source = self._sources["cpsc"]
        now = dt_util.utcnow()
        if (
            source.recalls is None
            or source.last_success is None
            or self._cpsc_full is None
            or now - self._cpsc_full > CPSC_FULL_REFRESH
        ):
            recalls = await self._client.cpsc_history(now.date())
            self._cpsc_full = now
            return recalls
        since = (source.last_success - CPSC_OVERLAP).date()
        return source.recalls | await self._client.cpsc_changes(since)

    async def _fetch_rss(self) -> dict[str, Recall]:
        # Keep older items: the feed can roll over before the page catches up.
        return (self._sources["fda_rss"].recalls or {}) | await self._client.fda_rss()

    async def _refresh_source(self, key: str, source: Source) -> bool:
        issue_id = f"source_{key}"
        try:
            recalls = await source.fetch()
        except FetchError as err:
            source.failures += 1
            LOGGER.log(
                30 if source.failures == 1 else 10, "Could not read %s: %s", source.name, err
            )
            if source.failures >= FAILURES_BEFORE_ISSUE:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="source_unavailable",
                    translation_placeholders={"source": source.name},
                )
            return False
        source.recalls = recalls
        source.last_success = dt_util.utcnow()
        source.failures = 0
        ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        return True

    async def _async_update_data(self) -> RecallData:
        now = dt_util.utcnow()
        due = [(key, source) for key, source in self._sources.items() if source.is_due(now)]
        results = await asyncio.gather(*(self._refresh_source(*pair) for pair in due))
        if any(results):
            await self._rebuild_index()
        return await self._check_household()

    async def _rebuild_index(self) -> None:
        cpsc, table, rss, openfda = (
            dict(self._sources[key].recalls or {}) for key in ("cpsc", "fda", "fda_rss", "openfda")
        )
        previous = self._index

        def build() -> dict[str, IndexedRecall]:
            index = {}
            for uid, recall in (cpsc | merge_fda(rss | table, openfda)).items():
                old = previous.get(uid)
                index[uid] = old if old and old.recall == recall else IndexedRecall(recall)
            return index

        self._index = await self.hass.async_add_executor_job(build)

    def _items(self) -> list[Item]:
        """Describe the devices and watched products of this household."""
        items = []
        registry = dr.async_get(self.hass)
        for entry in registry.devices:
            # Iterating yields ids up to Home Assistant 2026.10, entries later.
            device = registry.async_get(entry) if isinstance(entry, str) else entry
            if device is None:
                continue
            if device.disabled or device.entry_type is dr.DeviceEntryType.SERVICE:
                continue
            item = Item.from_device(
                f"device:{device.id}",
                device.name_by_user or device.name or device.model or "Device",
                device.manufacturer or "",
                f"{device.model or ''} {device.name or ''}",
                device.model_id or "",
            )
            if item:
                items.append(item)
        for subentry in self.config_entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_WATCH:
                continue
            category = subentry.data.get(CONF_CATEGORY, CATEGORY_ANY)
            items.append(
                Item.from_watch(
                    f"watch:{subentry.subentry_id}",
                    subentry.data.get(CONF_BRAND, ""),
                    subentry.data.get(CONF_PRODUCT, ""),
                    None if category == CATEGORY_ANY else Category(category),
                )
            )
        return items

    async def _check_household(self) -> RecallData:
        """Match, announce what is new and remember the result."""
        async with self._lock:
            items = self._items()
            index = list(self._index.values())
            today = dt_util.now().date()
            matches = await self.hass.async_add_executor_job(
                lambda: find_matches(items, (r for r in index if is_current(r.recall, today)))
            )
            # A source that has not answered since the restart cannot withdraw a match.
            found = {match.key for match in matches}
            item_keys = {item.key for item in items}
            matches += [
                match
                for match in self._known
                if match.key not in found
                and match.item_key in item_keys
                and self._sources[match.source].recalls is None
            ]
            self._known = matches
            self._announce()
            await self._save()
            return self._snapshot()

    def _snapshot(self) -> RecallData:
        now = dt_util.utcnow()
        essential = [source for source in self._sources.values() if source.essential]
        checked = [source.last_success for source in essential]
        return RecallData(
            matches=tuple(match for match in self._known if match.key not in self._dismissed),
            is_complete=all(
                source.recalls is not None
                and source.last_success is not None
                and now - source.last_success < STALE_AFTER
                for source in essential
            ),
            last_checked=min(filter(None, checked)) if all(checked) else None,
            sources={source.name: source.last_success for source in self._sources.values()},
        )

    @callback
    def _announce(self) -> None:
        """Raise a repair and fire an event for each likely match."""
        wanted = set()
        for match in self._known:
            if match.level is not Level.LIKELY or match.key in self._dismissed:
                continue
            wanted.add(match_issue_id(match))
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                match_issue_id(match),
                data={"match_key": match.key},
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                learn_more_url=match.url,
                translation_key="recall_match",
                translation_placeholders={
                    "item": _plain(match.item_name),
                    "title": _plain(match.title),
                    "date": match.date,
                    "url": match.url,
                    "hazard": _plain(match.hazard) or "See the notice.",
                    "remedy": _plain(match.remedy) or _default_remedy(match),
                },
            )
            if match.key not in self._announced:
                self._announced.add(match.key)
                self.hass.bus.async_fire(EVENT_MATCH_FOUND, match.as_dict())
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if domain == DOMAIN and issue_id.startswith("match_") and issue_id not in wanted:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    async def _save(self) -> None:
        await self._store.async_save(
            {
                "dismissed": self._dismissed,
                "announced": sorted(self._announced),
                "matches": [match.as_dict() for match in self._known],
                "last_success": {
                    key: source.last_success.isoformat() if source.last_success else None
                    for key, source in self._sources.items()
                },
            }
        )

    async def async_recheck(self) -> None:
        """Compare again without downloading, after the household changed."""
        self.async_set_updated_data(await self._check_household())

    async def async_dismiss(self, keys: Iterable[str]) -> None:
        """Hide matches for good."""
        now = dt_util.utcnow().isoformat()
        self._dismissed |= dict.fromkeys(keys, now)
        await self._apply_dismissals()

    async def async_restore(self, recall_id: str) -> bool:
        """Show a dismissed recall again."""
        keys = [key for key in self._dismissed if key.split("|", 1)[0] == recall_id]
        for key in keys:
            del self._dismissed[key]
        if keys:
            await self._apply_dismissals()
        return bool(keys)

    async def _apply_dismissals(self) -> None:
        async with self._lock:
            self._announce()
            await self._save()
        self.async_set_updated_data(self._snapshot())


def _plain(text: str) -> str:
    """Keep agency text from being read as Markdown."""
    for char in "\\`*[]<>|":
        text = text.replace(char, " ")
    return shorten(text, 1000, placeholder=" ...")
