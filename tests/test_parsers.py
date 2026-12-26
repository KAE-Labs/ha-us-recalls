"""Reading what the agencies send."""

import json

import pytest

from custom_components.us_recalls.models import Category
from custom_components.us_recalls.parsers import (
    ParseError,
    merge_fda,
    parse_cpsc,
    parse_fda_rss,
    parse_fda_table,
    parse_openfda,
    without_seller,
)

from .conftest import load


def test_cpsc():
    """Every field people need is there, retailers are not searched."""
    recall = next(r for r in parse_cpsc(load("cpsc.json")).values() if "Anker" in r.title)
    assert recall.date == "2025-06-12"
    assert recall.url.startswith("https://www.cpsc.gov/Recalls/")
    assert recall.hazard and recall.remedy
    assert "amazon" not in recall.text.casefold()


def test_fda_page_and_feed_share_ids():
    """The feed is replaced by the page entry, not listed twice."""
    table = parse_fda_table(load("fda_table.json"))
    feed = parse_fda_rss(load("fda_rss.xml"))
    assert len(feed) == 3
    assert len(set(table) & set(feed)) == 2
    assert all(r.url.startswith("https://www.fda.gov/safety/") for r in feed.values())


def test_pet_food_filed_as_food():
    """The FDA lists this cat food under Food & Beverages only."""
    rawr = next(r for r in parse_fda_table(load("fda_table.json")).values() if "RAWR" in r.title)
    assert rawr.categories == {Category.FOOD, Category.PET}


def test_merge_keeps_every_word():
    """A merged report still counts for matching."""
    table = parse_fda_table(load("fda_table.json"))
    reports, _ = parse_openfda(load("openfda_food.json"), Category.FOOD)
    merged = merge_fda(table, reports)
    assert len(merged) < len(table) + len(reports)
    everything = " ".join(r.text for r in merged.values())
    assert all(r.text in everything for r in reports.values())


@pytest.mark.parametrize("parser", [parse_cpsc, parse_fda_table, parse_fda_rss])
@pytest.mark.parametrize(
    "raw", [b"", b"[]", b"<html>Access Denied</html>", b'[{"a": 1}]', b'{"message": "x"}']
)
def test_changed_format_is_an_error(parser, raw):
    """Garbage must not look like "no recalls"."""
    with pytest.raises(ParseError):
        parser(raw)


@pytest.mark.parametrize(
    ("title", "gone", "kept"),
    [
        ("Speakers Recalled; Sold Exclusively on Amazon.com by Anker", "Amazon", "Anker"),
        ("Dressers Recalled; Sold on Amazon by Timechee", "Amazon", "Timechee"),
        ("Sakar Recalls Bottles; Sold Exclusively at Target", "Target", "Sakar"),
        ("Loungers Recalled; Exclusively on Amazon.com by Yoocaa Direct", "Amazon", "Yoocaa"),
        ("Chargers Recalled; Sold by Charmast Exclusively on Amazon.com", "Amazon", "Charmast"),
        ("Coolers Recalled; Imported by California Innovations and Sold at Costco", "Costco",
         "California"),
        ("Toys Recalled; Sold Exclusively on Temu.com through Outad", "Temu", "Outad"),
        ("Chairs Sold at Target Recalled by Acme", "Target", "Acme"),
    ],
)
def test_shop_is_not_the_brand(title, gone, kept):
    """The shop goes, the company stays."""
    assert gone not in without_seller(title)
    assert kept in without_seller(title)


def test_titles_without_a_shop_are_untouched():
    """A shop that recalls its own product is the brand."""
    for title in (
        "Amazon Recalls Amazon Basics Chairs sold with Cushions Due to Fall Hazard",
        "Smoke Detectors Recalled; Sold Exclusively by Vivint",
    ):
        assert without_seller(title) == title


def test_unsafe_links_are_replaced():
    """Only link to the agency."""
    rows = json.loads(load("cpsc.json"))[:1]
    rows[0]["URL"] = "javascript:alert(1)"
    assert next(iter(parse_cpsc(json.dumps(rows).encode()).values())).url == (
        "https://www.cpsc.gov/Recalls"
    )
