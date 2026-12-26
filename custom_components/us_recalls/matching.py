"""Decide whether a recall concerns an item. No Home Assistant imports.

Agencies rarely fill in a model field, so model numbers are looked up in the
recall text. Everything here is deliberately explainable: no scores, two levels.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
import re
import unicodedata

from .models import Category, Level, Match, Recall

MIN_CODE_LENGTH = 4
# "Model numbers beginning with WA50B": a recalled prefix this long is specific.
MIN_PREFIX_LENGTH = 5
# A food recall from years ago is about food that is long gone.
MAX_AGE_DAYS = {
    Category.FOOD: 365,
    Category.PET: 365,
    Category.DRUG: 3 * 365,
    Category.COSMETIC: 3 * 365,
}

_WORD = re.compile(r"[a-z0-9]+")
_CODE = re.compile(r"[a-z0-9]+(?:[-/._][a-z0-9]+)*")
_MEASURE = re.compile(
    r"\d+(?:w|v|a|k|g|ah|mah|wh|kwh|hz|ghz|mhz|mm|cm|in|inch|ft|oz|ml|lb|lbs|kg|mg|gal|"
    r"qt|ct|pk|pack|piece|pc|btu|cfm|st|nd|rd|th|x\d+)"
)
_NOT_CODES = {"80211", "gu10", "br30", "br40", "par38", "par30", "usb3", "usb2", "wifi6"}
_CORPORATE = {
    "ab", "ag", "bv", "co", "company", "corp", "corporation", "gmbh", "inc",
    "incorporated", "kg", "limited", "llc", "ltd", "nv", "plc", "sa", "sas", "srl", "the",
}  # fmt: skip
_SUFFIXES = {
    "electronics", "technologies", "technology", "group", "international", "usa",
    "america", "netherlands", "north", "appliances", "innovations",
}  # fmt: skip
# Home Assistant reports the legal manufacturer; recalls use the name on the box.
_ALIASES = {
    "signify": ("philips", "philips hue"),
    "google": ("google", "nest", "fitbit"),
    "tp link": ("tp link", "kasa", "tapo"),
    "bsh": ("bosch", "thermador", "gaggenau"),
    "electrolux": ("electrolux", "frigidaire"),
    "ge": ("ge", "general electric"),
    "ikea of sweden": ("ikea",),
    "resideo": ("resideo", "honeywell home", "first alert"),
    "whirlpool": ("whirlpool", "maytag", "kitchenaid", "amana", "jenn air"),
    "belkin": ("belkin", "wemo"),
    "instant brands": ("instant brands", "instant pot"),
}
_NO_BRAND = {"", "unknown", "generic", "none", "n a", "home assistant", "espressif", "tuya"}
_STOPWORDS = {
    "and", "for", "from", "in", "of", "on", "or", "the", "to", "with", "by", "a", "an",
    "all", "brand", "item", "model", "product", "new", "pack", "size", "smart", "home",
}  # fmt: skip
# Different names for the same kind of product.
_SYNONYMS = {
    "washing machine": "washer",
    "clothes washer": "washer",
    "air conditioner": "airconditioner",
    "air fryer": "airfryer",
    "coffee maker": "coffeemaker",
    "power bank": "powerbank",
    "portable charger": "powerbank",
    "fridge": "refrigerator",
    "television": "tv",
    "mac and cheese": "macaroni cheese",
}
_SYNONYM = re.compile(rf"\b(?:{'|'.join(_SYNONYMS)})(?=s?\b)")
# Words that say what a thing is. Used to pair a device with a recall of the
# same kind of product by the same brand.
_TYPES = {
    "adapter", "airconditioner", "airfryer", "alarm", "battery", "bed", "blanket", "blender",
    "blind", "bulb", "camera", "charger", "coffeemaker", "cooker", "cooktop", "crib",
    "dehumidifier", "detector",
    "dishwasher", "doorbell", "dryer", "extinguisher", "fan", "faucet", "fireplace", "freezer",
    "fryer", "furnace", "generator", "grill", "heater", "humidifier", "kettle", "lamp",
    "laptop", "lock", "microwave", "mower", "outlet", "oven", "powerbank", "pump",
    "purifier", "range",
    "refrigerator", "scooter", "shade", "smoker", "speaker", "stove", "switch",
    "thermostat", "toaster", "treadmill", "tv", "ups", "vacuum", "washer",
}  # fmt: skip


def normalize(text: str) -> str:
    """Lower-case, drop accents and punctuation, single spaces."""
    folded = unicodedata.normalize("NFKD", text.replace("&", " and ")).casefold()
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(_WORD.findall(folded.replace("'", "").replace("’", "")))


def normalize_brand(text: str) -> str:
    """Normalize a company name and drop Inc., LLC and friends."""
    words = normalize(text).replace("b v", "bv").split()
    return " ".join(word for word in words if word not in _CORPORATE)


def brand_names(manufacturer: str) -> tuple[str, ...]:
    """Return the names a recall could use for this manufacturer."""
    name = normalize_brand(manufacturer)
    words = name.split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    short = " ".join(words)
    if name in _NO_BRAND or short in _NO_BRAND:
        return ()
    return tuple(dict.fromkeys(_ALIASES.get(short, (short,))))


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes", "oes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def significant_words(text: str) -> frozenset[str]:
    """Return the singular words of a text that carry meaning."""
    text = _SYNONYM.sub(lambda found: _SYNONYMS[found[0]], normalize(text))
    return frozenset(
        _stem(word)
        for word in text.split()
        if (len(word) > 2 or word == "tv") and word not in _STOPWORDS
    )


def model_codes(text: str) -> frozenset[str]:
    """Return everything that looks like a model number, without punctuation."""
    codes = set()
    for token in _CODE.findall(text.casefold()):
        code = "".join(_WORD.findall(token))
        if len(code) < MIN_CODE_LENGTH or not any(char.isdigit() for char in code):
            continue
        # Bare numbers are mostly years, prices and quantities.
        if code.isdigit() and (len(code) < 5 or code.endswith("000")):
            continue
        if code in _NOT_CODES or _MEASURE.fullmatch(code):
            continue
        codes.add(code)
    return frozenset(codes)


@dataclass(frozen=True, slots=True)
class Item:
    """Something the household owns or wants to follow."""

    key: str
    name: str
    is_device: bool
    brands: tuple[str, ...]
    codes: frozenset[str]
    words: frozenset[str]
    category: Category | None = None

    @classmethod
    def from_device(
        cls, key: str, name: str, manufacturer: str, model: str, model_id: str
    ) -> Item | None:
        """Describe a Home Assistant device, or None if it cannot be matched."""
        brands = brand_names(manufacturer)
        codes = model_codes(f"{model} {model_id}")
        kinds = significant_words(f"{model} {name}") & _TYPES
        if not brands or not (codes or kinds):
            return None
        return cls(key, name, True, brands, codes, kinds)

    @classmethod
    def from_watch(cls, key: str, brand: str, product: str, category: Category | None) -> Item:
        """Describe a product typed in by the user."""
        brands = brand_names(brand)
        codes = model_codes(product)
        brand_words = {word for name in brands for word in significant_words(name)}
        words = frozenset(
            word
            for word in significant_words(_strip_codes(product, codes))
            if word not in brand_words
        )
        return cls(key, f"{brand} {product}".strip(), False, brands, codes, words, category)


def _strip_codes(text: str, codes: frozenset[str]) -> str:
    return " ".join(
        token for token in text.casefold().split() if "".join(_WORD.findall(token)) not in codes
    )


@dataclass(frozen=True)
class IndexedRecall:
    """A recall with its text prepared for searching."""

    recall: Recall
    subject: str = field(init=False)
    text: str = field(init=False)

    def __post_init__(self) -> None:
        """Normalize once, search many times."""
        object.__setattr__(self, "subject", f" {normalize(self.recall.subject)} ")
        object.__setattr__(self, "text", f" {normalize(self.recall.text)} ")

    @cached_property
    def codes(self) -> frozenset[str]:
        """Model numbers mentioned anywhere."""
        return model_codes(self.recall.text)

    @cached_property
    def subject_words(self) -> frozenset[str]:
        """What the recall is about."""
        return significant_words(self.recall.subject)

    @cached_property
    def text_words(self) -> frozenset[str]:
        """Every meaningful word."""
        return significant_words(self.recall.text)


def _mentions(names: Iterable[str], text: str) -> bool:
    return any(f" {name} " in text for name in names)


def _category_fits(item: Item, recall: Recall) -> bool:
    if item.is_device:
        return bool(recall.categories & {Category.HOUSEHOLD, Category.MEDICAL_DEVICE})
    if item.category is None:
        return True
    if not recall.categories:  # RSS: some FDA category, unknown which
        return item.category is not Category.HOUSEHOLD
    return item.category in recall.categories


def _is_prefix(short: str, code: str) -> bool:
    return len(short) >= MIN_PREFIX_LENGTH and not short.isdigit() and code.startswith(short)


def is_current(recall: Recall, today: date) -> bool:
    """Tell whether the recalled product could still be in the house."""
    limits = [MAX_AGE_DAYS.get(category) for category in recall.categories]
    if not limits or None in limits:
        return True
    return (today - date.fromisoformat(recall.date)).days <= max(limits)


def _code_level(item: Item, recall: IndexedRecall) -> Level | None:
    if item.codes & recall.codes:
        return Level.LIKELY
    level = None
    for mine in item.codes:
        for theirs in recall.codes:
            if _is_prefix(theirs, mine):
                return Level.LIKELY
            if _is_prefix(mine, theirs):
                level = Level.POSSIBLE
    return level


def match_level(item: Item, recall: IndexedRecall) -> Level | None:
    """Compare one item with one recall."""
    if not _category_fits(item, recall.recall):
        return None

    if not item.brands:
        if item.codes & recall.codes:
            return Level.POSSIBLE
        if item.words and item.words <= recall.subject_words:
            return Level.POSSIBLE
        return None

    if not _mentions(item.brands, recall.text):
        return None
    if item.codes and (level := _code_level(item, recall)):
        return level
    if not _mentions(item.brands, recall.subject):
        return None

    if item.is_device:
        return Level.POSSIBLE if item.words & recall.subject_words else None

    if not item.words:
        # Only a brand was given: the user chose to follow it.
        return None if item.codes else Level.POSSIBLE
    if item.words <= recall.text_words and Category.HOUSEHOLD not in recall.recall.categories:
        return Level.LIKELY
    if len(item.words & recall.text_words) * 2 >= len(item.words):
        return Level.POSSIBLE
    return None


def find_matches(items: Iterable[Item], recalls: Iterable[IndexedRecall]) -> list[Match]:
    """Compare every item with every recall, newest recall first."""
    recalls = list(recalls)
    by_brand: dict[tuple[str, ...], list[IndexedRecall]] = {}
    matches = []
    for item in items:
        if item.brands not in by_brand:
            by_brand[item.brands] = (
                [r for r in recalls if _mentions(item.brands, r.text)] if item.brands else recalls
            )
        for indexed in by_brand[item.brands]:
            if (level := match_level(item, indexed)) is None:
                continue
            recall = indexed.recall
            matches.append(
                Match(
                    recall_id=recall.uid,
                    source=recall.source,
                    item_key=item.key,
                    item_name=item.name,
                    level=level,
                    date=recall.date,
                    title=recall.title,
                    hazard=recall.hazard,
                    remedy=recall.remedy,
                    url=recall.url,
                )
            )
    return sorted(matches, key=lambda match: (match.date, match.key), reverse=True)
