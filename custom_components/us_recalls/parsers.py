"""Turn raw agency responses into Recall objects. No Home Assistant imports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import html
import json
import re
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from .matching import normalize_brand, significant_words
from .models import Category, Recall

FDA_SITE = "https://www.fda.gov"
# Single enforcement reports have no page of their own.
FDA_REPORTS_URL = (
    f"{FDA_SITE}/safety/recalls-market-withdrawals-safety-alerts/enforcement-reports"
)
MERGE_WINDOW_DAYS = 60

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_PET = re.compile(r"\b(?:pets?|dogs?|cats?|puppy|puppies|kittens?|canine|feline)\b", re.IGNORECASE)
# "; Sold Exclusively on Amazon.com by Anker" names a shop, then the company.
# "Sold by Vivint" may name either, so it stays: a stray possible match beats a missed recall.
_SELLER = re.compile(
    r"\b(?:(?:sold|available)(?:\s+(?:exclusively|only|online))*|exclusively)"
    r"\s+(?:on|at|through|from|via)\s+.+?(?=\s+(?:by|through)\s|\s+due\s+to\s|[;:(]|$)",
    re.IGNORECASE,
)
_FDA_CATEGORIES = {
    "food & beverages": Category.FOOD,
    "drugs": Category.DRUG,
    "biologics": Category.DRUG,
    "dietary supplements": Category.DRUG,
    "medical devices": Category.MEDICAL_DEVICE,
    "animal & veterinary": Category.PET,
    "cosmetics": Category.COSMETIC,
}


class ParseError(Exception):
    """The response does not look like what this agency normally sends."""


def clean(value: Any) -> str:
    """Strip markup, entities and repeated whitespace."""
    text = html.unescape(html.unescape(str(value or "")))
    return _SPACE.sub(" ", _TAG.sub(" ", text)).strip()


def without_seller(title: str) -> str:
    """Drop the shop from a recall title, so it is not taken for the brand."""
    return _SELLER.sub(" ", title)


def _load(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError as err:
        raise ParseError("response is not JSON") from err


def _names(items: Iterable[dict[str, Any]] | None, key: str = "Name") -> str:
    return " ".join(filter(None, (clean(item.get(key)) for item in items or [])))


def _checked(rows: list[Any], recalls: dict[str, Recall]) -> dict[str, Recall]:
    """Refuse a response we mostly failed to read: the format has changed."""
    if not rows or len(recalls) < len(rows) / 2:
        raise ParseError(f"understood only {len(recalls)} of {len(rows)} entries")
    return recalls


def parse_cpsc(raw: bytes, *, allow_empty: bool = False) -> dict[str, Recall]:
    """Parse the CPSC recall API."""
    rows = _load(raw)
    if not isinstance(rows, list):
        raise ParseError("expected a list of recalls")
    if not rows and allow_empty:
        return {}
    recalls: dict[str, Recall] = {}
    for row in rows:
        try:
            number = clean(row["RecallNumber"]) or str(row["RecallID"])
            published = date.fromisoformat(row["RecallDate"][:10]).isoformat()
            title = clean(row["Title"])
            products = row.get("Products")
            subject = " ".join(
                (
                    without_seller(title),
                    _names(products),
                    _names(products, "Type"),
                    _names(row.get("Manufacturers")),
                    _names(row.get("Importers")),
                )
            )
            url = clean(row.get("URL"))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if urlsplit(url).hostname not in ("www.cpsc.gov", "cpsc.gov"):
            url = "https://www.cpsc.gov/Recalls"
        uid = f"cpsc:{number}"
        recalls[uid] = Recall(
            uid=uid,
            source="cpsc",
            date=published,
            title=title,
            subject=subject,
            text=" ".join(
                (
                    title,
                    subject,
                    clean(row.get("Description")),
                    _names(products, "Model"),
                    _names(products, "Description"),
                    _names(row.get("ProductUPCs"), "UPC"),
                )
            ),
            categories=frozenset({Category.HOUSEHOLD}),
            hazard=_names(row.get("Hazards")),
            remedy=_names(row.get("Remedies")),
            url=url,
        )
    return _checked(rows, recalls)


def _fda_uid(path: str) -> str:
    return f"fda:{path.rstrip('/').rsplit('/', 1)[-1]}"


def _with_pet(categories: set[Category], text: str) -> frozenset[Category]:
    """Pet food is often filed under plain "Food & Beverages"."""
    if categories and _PET.search(text):
        categories.add(Category.PET)
    return frozenset(categories)


def parse_fda_table(raw: bytes) -> dict[str, Recall]:
    """Parse the JSON file behind the table on the FDA recalls page."""
    rows = _load(raw)
    if not isinstance(rows, list):
        raise ParseError("expected a list of recalls")
    recalls: dict[str, Recall] = {}
    for row in rows:
        try:
            path = row["path"]
            published = datetime.strptime(row["field_change_date_2"], "%m/%d/%Y")
            brand = clean(row["field_brand_name"])
            product = clean(row["field_product_description"])
            company = clean(row["field_company_name"])
        except (KeyError, TypeError, ValueError):
            continue
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        kinds = clean(row.get("field_regulated_product_field")).casefold().split(",")
        subject = f"{brand} {company} {product}"
        uid = _fda_uid(path)
        recalls[uid] = Recall(
            uid=uid,
            source="fda",
            date=published.date().isoformat(),
            title=f"{brand}: {product}" if brand else product,
            subject=subject,
            text=f"{subject} {path.rsplit('/', 1)[-1].replace('-', ' ')}",
            categories=_with_pet(
                {_FDA_CATEGORIES[k.strip()] for k in kinds if k.strip() in _FDA_CATEGORIES},
                subject,
            ),
            hazard=clean(row.get("field_recall_reason_description")),
            remedy="",
            url=f"{FDA_SITE}{path}",
        )
    return _checked(rows, recalls)


def parse_fda_rss(raw: bytes) -> dict[str, Recall]:
    """Parse the FDA recalls RSS feed (the 20 newest notices)."""
    if b"<!ENTITY" in raw:
        raise ParseError("unexpected entity declaration")
    try:
        rows = list(ET.fromstring(raw).iter("item"))
    except ET.ParseError as err:
        raise ParseError("response is not XML") from err
    recalls: dict[str, Recall] = {}
    for row in rows:
        title = clean(row.findtext("title"))
        path = urlsplit(clean(row.findtext("link"))).path
        try:
            published = parsedate_to_datetime(row.findtext("pubDate") or "")
        except ValueError:
            continue
        if not title or not path.startswith("/"):
            continue
        summary = clean(row.findtext("description"))
        uid = _fda_uid(path)
        recalls[uid] = Recall(
            uid=uid,
            source="fda",
            date=published.date().isoformat(),
            title=title,
            subject=title,
            text=f"{title} {summary}",
            categories=frozenset(),
            hazard=summary,
            remedy="",
            url=f"{FDA_SITE}{path}",
        )
    return _checked(rows, recalls)


def parse_openfda(raw: bytes, category: Category) -> tuple[dict[str, Recall], int]:
    """Parse one page of openFDA enforcement reports; also return the total."""
    data = _load(raw)
    try:
        rows = data["results"]
        total = int(data["meta"]["results"]["total"])
    except (KeyError, TypeError, ValueError) as err:
        raise ParseError("expected openFDA results") from err
    recalls: dict[str, Recall] = {}
    for row in rows:
        try:
            uid = f"openfda:{row['recall_number']}"
            started = datetime.strptime(
                row.get("recall_initiation_date") or row["report_date"], "%Y%m%d"
            )
            firm = clean(row["recalling_firm"])
            product = clean(row["product_description"])
        except (KeyError, TypeError, ValueError):
            continue
        subject = f"{firm} {product}"
        recalls[uid] = Recall(
            uid=uid,
            source="openfda",
            date=started.date().isoformat(),
            title=f"{firm}: {product}"[:250],
            subject=subject,
            text=f"{subject} {clean(row.get('code_info'))[:500]}",
            categories=_with_pet({category}, subject),
            hazard=clean(row.get("reason_for_recall")),
            remedy="",
            url=FDA_REPORTS_URL,
        )
    return _checked(rows, recalls), total


def merge_fda(fda: dict[str, Recall], openfda: dict[str, Recall]) -> dict[str, Recall]:
    """Fold enforcement reports into the FDA notice about the same recall.

    The report's wording is added to the notice instead of being dropped, so a
    wrong merge can never hide a product from the matcher.
    """
    merged = dict(fda)
    by_company: dict[str, list[str]] = {}
    for uid, recall in openfda.items():
        by_company.setdefault(normalize_brand(recall.title.split(":", 1)[0]), []).append(uid)
    leftover = dict(openfda)
    for uid, notice in fda.items():
        haystack = f" {normalize_brand(notice.subject)} "
        words = significant_words(notice.subject)
        for company, report_ids in by_company.items():
            if not company or f" {company} " not in haystack:
                continue
            company_words = significant_words(company)
            for report_id in report_ids:
                report = leftover.get(report_id)
                if report is None:
                    continue
                gap = abs((date.fromisoformat(notice.date) - date.fromisoformat(report.date)).days)
                shared = (words & significant_words(report.subject)) - company_words
                if gap > MERGE_WINDOW_DAYS or not shared:
                    continue
                current = merged[uid]
                merged[uid] = replace(
                    current,
                    subject=f"{current.subject} {report.subject}",
                    text=f"{current.text} {report.text}",
                    categories=current.categories | report.categories,
                )
                del leftover[report_id]
    return merged | leftover
