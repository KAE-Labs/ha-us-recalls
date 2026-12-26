"""Shared fixtures. The recalls are real ones, trimmed."""

from pathlib import Path
from unittest.mock import patch

import pytest

from custom_components.us_recalls.api import FetchError, RecallClient
from custom_components.us_recalls.const import DOMAIN
from pytest_homeassistant_custom_component.common import MockConfigEntry

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> bytes:
    """Read a fixture."""
    return (FIXTURES / name).read_bytes()


class FakeWeb:
    """Answers for the agencies; any of them can be broken."""

    def __init__(self) -> None:
        self.broken: set[str] = set()
        self.requests: list[str] = []

    def answer(self, url: str) -> bytes:
        """Return what the site would."""
        self.requests.append(url)
        for part, name in {
            "saferproducts.gov": "cpsc.json",
            "recalls-market-withdrawals.json": "fda_table.json",
            "rss.xml": "fda_rss.xml",
            "food/enforcement": "openfda_food.json",
            "drug/enforcement": "openfda_drug.json",
        }.items():
            if part in url:
                if name in self.broken:
                    raise FetchError("503")
                return load(name)
        raise AssertionError(f"unexpected request {url}")


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration."""


@pytest.fixture
def web():
    """Replace the network."""
    fake = FakeWeb()

    async def get(self, url):
        return fake.answer(str(url))

    with patch.object(RecallClient, "_get", get):
        yield fake


@pytest.fixture
def entry(hass, freezer):
    """Return a config entry, on the day the fixtures were recorded."""
    freezer.move_to("2026-12-25 12:00:00+00:00")
    entry = MockConfigEntry(domain=DOMAIN, title="US Recalls", data={})
    entry.add_to_hass(hass)
    return entry
