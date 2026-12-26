"""Plain data types shared by the parsers, the matcher and Home Assistant."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class Level(StrEnum):
    """How sure we are that a recall concerns an item."""

    LIKELY = "likely"
    POSSIBLE = "possible"


class Category(StrEnum):
    """Kinds of product a recall or a watched product can belong to."""

    HOUSEHOLD = "household"
    FOOD = "food"
    DRUG = "drug"
    MEDICAL_DEVICE = "medical_device"
    COSMETIC = "cosmetic"
    PET = "pet"


@dataclass(frozen=True, slots=True)
class Recall:
    """One recall notice, whichever agency published it."""

    uid: str
    source: str
    date: str
    title: str
    # What the recall is about: brands, company, product names. Never retailers.
    subject: str
    # Everything worth searching for model numbers and product words.
    text: str
    # Empty when the source does not say (the FDA RSS feed).
    categories: frozenset[Category]
    hazard: str
    remedy: str
    url: str


@dataclass(frozen=True, slots=True)
class Match:
    """A recall that may concern something the household owns."""

    recall_id: str
    source: str
    item_key: str
    item_name: str
    level: Level
    date: str
    title: str
    hazard: str
    remedy: str
    url: str

    @property
    def key(self) -> str:
        """Identify this recall for this item."""
        return f"{self.recall_id}|{self.item_key}"

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly copy."""
        return {**asdict(self), "level": self.level.value}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Match:
        """Rebuild a match from storage."""
        return cls(**{**data, "level": Level(data["level"])})
