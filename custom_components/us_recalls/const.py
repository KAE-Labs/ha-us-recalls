"""Constants for US Recalls."""

from datetime import timedelta
import logging

DOMAIN = "us_recalls"
LOGGER = logging.getLogger(__package__)

SUBENTRY_WATCH = "watch"
CONF_BRAND = "brand"
CONF_PRODUCT = "product"
CONF_CATEGORY = "category"
CATEGORY_ANY = "any"

EVENT_MATCH_FOUND = f"{DOMAIN}_match_found"

UPDATE_INTERVAL = timedelta(hours=1)
HISTORY_YEARS = 10
OPENFDA_DAYS = 180
# After this long without a good answer, "no recalls" is no longer a safe claim.
STALE_AFTER = timedelta(hours=48)
FAILURES_BEFORE_ISSUE = 3
MAX_LISTED = 20
