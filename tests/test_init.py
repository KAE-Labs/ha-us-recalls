"""The integration inside Home Assistant."""

from datetime import timedelta

import pytest

from custom_components.us_recalls.const import DOMAIN, EVENT_MATCH_FOUND
from homeassistant.config_entries import SOURCE_USER
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

ACTIVE = "binary_sensor.us_recalls_recall_active"
LIKELY = "sensor.us_recalls_likely_matches"
POSSIBLE = "sensor.us_recalls_possible_matches"


async def start(hass, entry):
    """Set up and wait for the first download."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def tick(hass, freezer, **delta):
    """Let time pass."""
    freezer.tick(timedelta(**delta))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def add_device(hass, entry, manufacturer="Anker", model="PowerCore", model_id="A1263"):
    """Add a device, by default a recalled power bank."""
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", model)},
        manufacturer=manufacturer,
        model=model,
        model_id=model_id,
        name="Power bank",
    )


def match_issues(hass):
    """Return the open recall repairs."""
    return [i for (d, k), i in ir.async_get(hass).issues.items() if k.startswith("match_")]


async def add_watch(hass, entry, **data):
    """Go through the add dialog."""
    flow = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "watch"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


async def test_nothing_recalled(hass, entry, web):
    """All sources answered and nothing matches."""
    await start(hass, entry)
    assert hass.states.get(ACTIVE).state == "off"
    assert hass.states.get(LIKELY).state == "0"
    assert hass.states.get("sensor.us_recalls_last_checked").state.startswith("2026-12-25T12:00")
    assert not match_issues(hass)


async def test_recalled_device(hass, entry, web):
    """A recalled device is loud once."""
    add_device(hass, entry)
    events = async_capture_events(hass, EVENT_MATCH_FOUND)
    await start(hass, entry)
    assert hass.states.get(ACTIVE).state == "on"
    recall = hass.states.get(LIKELY).attributes["recalls"][0]
    assert recall["item_name"] == "Power bank"
    assert len(match_issues(hass)) == len(events) == 1
    assert events[0].data["recall_id"] == recall["recall_id"]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(events) == 1
    assert len(match_issues(hass)) == 1


async def test_possible_is_quiet(hass, entry, web):
    """Possible matches are listed, nothing more."""
    add_device(hass, entry, "Ring", "Doorbell Pro", None)
    events = async_capture_events(hass, EVENT_MATCH_FOUND)
    await start(hass, entry)
    assert hass.states.get(ACTIVE).state == "off"
    assert hass.states.get(POSSIBLE).state == "1"
    assert not events and not match_issues(hass)


async def test_new_device_is_checked(hass, entry, web, freezer):
    """No need to wait for the next download."""
    await start(hass, entry)
    requests = len(web.requests)
    add_device(hass, entry)
    await tick(hass, freezer, seconds=11)
    assert hass.states.get(ACTIVE).state == "on"
    assert len(web.requests) == requests


async def test_watchlist(hass, entry, web):
    """Add, edit and remove a watched product."""
    await start(hass, entry)
    result = await add_watch(
        hass, entry, brand="Ballerina Farm", product="tomato relish", category="food"
    )
    assert result["type"] == "create_entry"
    assert hass.states.get(ACTIVE).state == "on"
    subentry_id = next(iter(entry.subentries))

    flow = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        flow["flow_id"], {"brand": "Ballerina Farm", "category": "any"}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ACTIVE).state == "off"
    assert hass.states.get(POSSIBLE).state == "1"
    assert not match_issues(hass)

    hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(POSSIBLE).state == "0"


async def test_watchlist_needs_something(hass, entry, web):
    """An empty product would match everything or nothing."""
    await start(hass, entry)
    result = await add_watch(hass, entry, product="  ", category="any")
    assert result["errors"] == {"base": "nothing_to_match"}


async def test_dismiss_and_restore(hass, entry, web):
    """Dismissals survive a restart and can be undone."""
    add_device(hass, entry)
    await start(hass, entry)
    recall_id = hass.states.get(LIKELY).attributes["recalls"][0]["recall_id"]
    await hass.services.async_call(DOMAIN, "dismiss", {"recall_id": recall_id}, blocking=True)
    assert hass.states.get(ACTIVE).state == "off"
    assert not match_issues(hass)

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ACTIVE).state == "off"

    await hass.services.async_call(DOMAIN, "restore", {"recall_id": recall_id}, blocking=True)
    assert hass.states.get(ACTIVE).state == "on"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "restore", {"recall_id": "nope"}, blocking=True)


async def test_dismiss_from_repairs(hass, entry, web, hass_client):
    """The fix button dismisses."""
    assert await async_setup_component(hass, "repairs", {})
    add_device(hass, entry)
    await start(hass, entry)
    client = await hass_client()
    issue = match_issues(hass)[0]
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue.issue_id}
    )
    flow = await response.json()
    assert flow["step_id"] == "confirm"
    assert "Anker" in flow["description_placeholders"]["title"]
    assert flow["description_placeholders"]["url"].startswith("https://www.cpsc.gov/Recalls/")
    response = await client.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert (await response.json())["type"] == "create_entry"
    assert hass.states.get(ACTIVE).state == "off"
    assert not match_issues(hass)


async def test_advice_without_instructions(hass, entry, web):
    """FDA lists carry no instructions, and medicine must not be stopped blindly."""
    await start(hass, entry)
    await add_watch(hass, entry, brand="Ballerina Farm", product="tomato relish", category="food")
    remedy = match_issues(hass)[0].translation_placeholders["remedy"]
    assert remedy.startswith("Do not eat or use it")
    assert "doctor or pharmacist before you stop" in remedy


async def test_get_matches(hass, entry, web):
    """Scripts can read everything."""
    add_device(hass, entry)
    await start(hass, entry)
    response = await hass.services.async_call(
        DOMAIN, "get_matches", blocking=True, return_response=True
    )
    assert response["matches"][0]["level"] == "likely"


@pytest.mark.parametrize("name", ["cpsc.json", "fda_table.json", "openfda_drug.json"])
async def test_broken_source_is_not_all_clear(hass, entry, web, freezer, name):
    """Unknown, then a repair, then back to normal."""
    web.broken = {name}
    await start(hass, entry)
    assert hass.states.get(ACTIVE).state == "unknown"
    assert hass.states.get("sensor.us_recalls_last_checked").state == "unknown"
    for _ in range(2):
        await tick(hass, freezer, hours=1, seconds=5)
    issues = [k for d, k in ir.async_get(hass).issues if k.startswith("source_")]
    assert len(issues) == 1

    web.broken = set()
    await tick(hass, freezer, hours=1, seconds=5)
    assert hass.states.get(ACTIVE).state == "off"
    assert not [k for d, k in ir.async_get(hass).issues if k.startswith("source_")]


async def test_source_goes_stale(hass, entry, web, freezer):
    """A source that worked once is not trusted forever."""
    await start(hass, entry)
    web.broken = {"cpsc.json"}
    await tick(hass, freezer, hours=13)
    assert hass.states.get(ACTIVE).state == "off"
    await tick(hass, freezer, hours=40)
    assert hass.states.get(ACTIVE).state == "unknown"


async def test_known_recall_survives_outage(hass, entry, web):
    """A restart during an outage does not hide a known recall."""
    add_device(hass, entry)
    await start(hass, entry)
    web.broken = {"cpsc.json"}
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ACTIVE).state == "on"
    assert len(match_issues(hass)) == 1


async def test_polling_is_gentle(hass, entry, web, freezer):
    """Only the small feed is read every hour."""
    await start(hass, entry)
    assert len(web.requests) == 5
    web.requests.clear()
    await tick(hass, freezer, hours=1, seconds=5)
    assert len(web.requests) == 1 and "rss.xml" in web.requests[0]
    web.requests.clear()
    await tick(hass, freezer, hours=12)
    assert len(web.requests) == 3
    assert any("LastPublishDateStart=2026-11-25" in url for url in web.requests)


async def test_fda_page_is_not_a_stale_copy(hass, entry, web, freezer):
    """FDA's cache serves old copies unless the address changes."""
    await start(hass, entry)
    await tick(hass, freezer, hours=12)
    urls = [url for url in web.requests if "recalls-market-withdrawals.json" in url]
    assert len(urls) == len(set(urls)) == 2
    assert urls[0].endswith("?_=2026122512")


async def test_setup_flow(hass, web):
    """One click."""
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert again["reason"] == "single_instance_allowed"


async def test_removal_forgets(hass, entry, web, hass_storage):
    """Nothing stays behind."""
    await start(hass, entry)
    assert DOMAIN in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    assert DOMAIN not in hass_storage
