"""Download recalls. Nothing about the household is ever sent."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import HISTORY_YEARS, OPENFDA_DAYS
from .models import Category, Recall
from .parsers import ParseError, parse_cpsc, parse_fda_rss, parse_fda_table, parse_openfda

CPSC_URL = "https://www.saferproducts.gov/RestWebServices/Recall"
FDA_TABLE_URL = "https://www.fda.gov/datatables-json/recalls-market-withdrawals.json"
FDA_RSS_URL = "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/recalls/rss.xml"
OPENFDA_URL = "https://api.fda.gov/{}/enforcement.json"

TIMEOUT = ClientTimeout(total=120)
MAX_BYTES = 60 * 1024 * 1024
OPENFDA_PAGE = 1000
OPENFDA_MAX_PAGES = 10


class FetchError(Exception):
    """An agency could not be reached or sent something unusable."""


class RecallClient:
    """Fetch and parse each source."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Use the shared Home Assistant session."""
        self._hass = hass
        self._session: ClientSession = async_get_clientsession(hass)

    async def _get(self, url: URL) -> bytes:
        try:
            async with self._session.get(url, timeout=TIMEOUT) as response:
                response.raise_for_status()
                chunks = []
                size = 0
                async for chunk in response.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise FetchError("response is too large")
                    chunks.append(chunk)
                return b"".join(chunks)
        except (ClientError, TimeoutError) as err:
            raise FetchError(str(err) or type(err).__name__) from err

    async def _parse[T](self, parser: Callable[..., T], *args: object) -> T:
        try:
            return await self._hass.async_add_executor_job(parser, *args)
        except ParseError as err:
            raise FetchError(str(err)) from err

    async def cpsc_history(self, today: date) -> dict[str, Recall]:
        """Return every household product recall of the last ten years."""
        start = today - timedelta(days=round(365.25 * HISTORY_YEARS))
        raw = await self._get(
            URL(CPSC_URL).with_query(format="json", RecallDateStart=start.isoformat())
        )
        return await self._parse(parse_cpsc, raw)

    async def cpsc_changes(self, since: date) -> dict[str, Recall]:
        """Return recalls published or updated since a date."""
        raw = await self._get(
            URL(CPSC_URL).with_query(format="json", LastPublishDateStart=since.isoformat())
        )
        return await self._parse(lambda data: parse_cpsc(data, allow_empty=True), raw)

    async def fda_table(self) -> dict[str, Recall]:
        """Return the notices listed on the FDA recalls page."""
        # Without a changing query, FDA's cache can answer with a copy that is days old.
        # Changing it hourly lets installations share a fresh copy.
        url = URL(FDA_TABLE_URL).with_query(_=dt_util.utcnow().strftime("%Y%m%d%H"))
        return await self._parse(parse_fda_table, await self._get(url))

    async def fda_rss(self) -> dict[str, Recall]:
        """Return the newest FDA notices."""
        return await self._parse(parse_fda_rss, await self._get(URL(FDA_RSS_URL)))

    async def openfda(self, today: date) -> dict[str, Recall]:
        """Return recent food and drug enforcement reports."""
        start = today - timedelta(days=OPENFDA_DAYS)
        found: dict[str, Recall] = {}
        for category in (Category.FOOD, Category.DRUG):
            for page in range(OPENFDA_MAX_PAGES):
                query = (
                    f"search=report_date:[{start:%Y%m%d}+TO+{today:%Y%m%d}]"
                    f"&sort=report_date:desc&limit={OPENFDA_PAGE}&skip={page * OPENFDA_PAGE}"
                )
                base = OPENFDA_URL.format(category.value)
                raw = await self._get(URL(f"{base}?{query}", encoded=True))
                recalls, total = await self._parse(parse_openfda, raw, category)
                found |= recalls
                if (page + 1) * OPENFDA_PAGE >= total:
                    break
        return found
