"""The matcher, on real recalls."""

from datetime import date

import pytest

from custom_components.us_recalls.matching import (
    IndexedRecall,
    Item,
    brand_names,
    find_matches,
    is_current,
    model_codes,
    significant_words,
)
from custom_components.us_recalls.models import Category, Level
from custom_components.us_recalls.parsers import (
    merge_fda,
    parse_cpsc,
    parse_fda_rss,
    parse_fda_table,
    parse_openfda,
)

from .conftest import load


@pytest.fixture(scope="module")
def recalls():
    """Index every fixture."""
    openfda = {}
    for category in (Category.FOOD, Category.DRUG):
        openfda |= parse_openfda(load(f"openfda_{category}.json"), category)[0]
    fda = parse_fda_rss(load("fda_rss.xml")) | parse_fda_table(load("fda_table.json"))
    everything = parse_cpsc(load("cpsc.json")) | merge_fda(fda, openfda)
    return [IndexedRecall(recall) for recall in everything.values()]


def levels(item, recalls):
    """Return {title start: level}."""
    return {match.title[:20]: match.level for match in find_matches([item], recalls)}


@pytest.mark.parametrize(
    ("manufacturer", "model", "expected"),
    [
        ("Anker", "PowerCore 10000 A1263", {"More than One Millio": Level.LIKELY}),
        # Recalled as the "WA50B" series.
        ("Samsung Electronics", "WA50B5100AV/US", {"Samsung Recalls Top-": Level.LIKELY}),
        # Same kind of product, but this series is not in the recall.
        ("Samsung", "WA50R5400AV washer", {"Samsung Recalls Top-": Level.POSSIBLE}),
        ("Ring", "Doorbell Pro", {"Ring Recalls Video D": Level.POSSIBLE}),
        ("Samsung", "QN65Q80 TV", {}),
        ("LG", "WA50B5100AV", {}),
        ("Peloton", "Something", {}),
        # "Sold Exclusively on Amazon.com by Anker" is about Anker speakers.
        ("Amazon", "Speaker Group", {}),
        ("Anker", "Soundcore speaker", {"Anker Soundcore Lith": Level.POSSIBLE}),
    ],
)
def test_devices(recalls, manufacturer, model, expected):
    """Model numbers decide; brand alone does nothing."""
    item = Item.from_device("d", "Thing", manufacturer, model, "")
    assert (levels(item, recalls) if item else {}) == expected


@pytest.mark.parametrize(
    ("brand", "product", "category", "expected"),
    [
        ("Ballerina Farm", "tomato relish", Category.FOOD, Level.LIKELY),
        ("Church Brothers", "salad kits", Category.FOOD, Level.LIKELY),
        ("RAWR", "cat food", Category.PET, Level.LIKELY),
        ("RAWR", "cat food", Category.HOUSEHOLD, None),
        ("RAWR", "", None, Level.POSSIBLE),
        ("RAWR", "beef", Category.FOOD, None),
        ("DeWalt", "miter saw DWS779", None, Level.LIKELY),
        ("DeWalt", "miter saw", None, Level.POSSIBLE),
        ("", "cefdinir", Category.DRUG, Level.POSSIBLE),
        ("Oreo", "cookies", Category.FOOD, None),
        ("Amazon", "speaker", None, None),
        ("Amazon", "desk chair", None, Level.POSSIBLE),
    ],
)
def test_watchlist(recalls, brand, product, category, expected):
    """Food has no model number, so brand and product are enough."""
    found = set(levels(Item.from_watch("w", brand, product, category), recalls).values())
    assert found == ({expected} if expected else set())


def test_model_codes():
    """Measurements, years and quantities are not model numbers."""
    assert model_codes("Models SM-N930F and 52-3200, 2016, 120V, 10000 units, 24 oz, 802.11") == {
        "smn930f",
        "523200",
    }


def test_brand_names():
    """Legal names lead to the name on the box."""
    assert brand_names("Signify Netherlands B.V.") == ("philips", "philips hue")
    assert brand_names("LG Electronics, Inc.") == ("lg",)
    assert brand_names("Boar's Head") == ("boars head",)
    assert brand_names("Unknown") == ()


def test_synonyms_and_plurals():
    """People and agencies use different words."""
    assert significant_words("Washing Machines") == significant_words("washer")
    assert significant_words("Batteries, sandwiches") == {"battery", "sandwich"}


def test_old_food_is_ignored(recalls):
    """Old food is gone; an old saw is still in the garage."""
    by_title = {r.recall.title[:10]: r.recall for r in recalls}
    later = date(2028, 6, 1)
    assert is_current(by_title["DeWALT Rec"], later)
    assert not is_current(by_title["Church Bro"], later)
    # The feed does not say what kind of product it is, so keep it.
    assert is_current(by_title["Ballerina "], later)
