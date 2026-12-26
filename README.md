![US Recalls: Home Assistant tells you when something you own is recalled.](https://raw.githubusercontent.com/KAE-Labs/ha-us-recalls/main/images/banner.png)

# US Recalls for Home Assistant

Tells you when something you own, eat or take is recalled in the United States. It compares the devices already in Home Assistant, plus a watchlist you write, with recalls from the Consumer Product Safety Commission (CPSC) and the Food and Drug Administration (FDA).

- No account and no API key.
- Matching happens inside Home Assistant. Your devices and watchlist are never sent anywhere.
- If an agency's data cannot be read, the main sensor says *unknown*, not "all clear".

> **Beta.** Matching is new and will sometimes be wrong. Please [report wrong or missed matches](https://github.com/KAE-Labs/ha-us-recalls/issues) with the brand, the model and the recall link.

> This is an independent project. It is not run or endorsed by the CPSC, the FDA or any government agency. It can miss recalls. Always check the official notice, including model and lot numbers, before acting.

## Install

1. In HACS (called **Marketplace** from Home Assistant 2026.11), add `https://github.com/KAE-Labs/ha-us-recalls` as a custom repository of type **Integration**.
2. Download **US Recalls** and restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and choose **US Recalls**.

Needs Home Assistant 2026.10 or later.

## Watch a product

Open the integration and select **Add watched product**. Fill in a brand, a product, or both.

| You enter | You get |
|---|---|
| DeWalt, `miter saw DWS779` | An alert if that model is recalled |
| DeWalt, `miter saw` | DeWalt miter saw recalls, listed as possible |
| Ballerina Farm, `tomato relish` (food) | An alert if it is recalled |
| Peloton, nothing | Every Peloton recall, listed as possible |

## How matching works

| Level | When | What happens |
|---|---|---|
| **Likely** | Brand and model number match. For food, medicine, supplements, cosmetics and pet products: brand and every product word match. | Repair notice, event, and **Recall active** turns on |
| **Possible** | Same brand and same kind of product, or a watched product without enough detail | Listed in the **Possible matches** sensor, no alert |

The brand alone never matches a device. Food and pet recalls older than a year, and drug and cosmetic recalls older than three years, are ignored.

The CPSC rarely fills in its model number field, so model numbers are looked up in the text of the notice. When a notice only lists models in a picture or on another site, the best this integration can do is a possible match.

## Entities

| Entity | Meaning |
|---|---|
| `binary_sensor.us_recalls_recall_active` | On when there is a likely match; unknown when a source could not be read for 48 hours |
| `sensor.us_recalls_likely_matches` | Count, with the newest 20 in the `recalls` attribute |
| `sensor.us_recalls_possible_matches` | Same, for possible matches |
| `sensor.us_recalls_last_checked` | When the source that is furthest behind last answered |

Dismiss a recall from **Settings > Repairs**, or with the `us_recalls.dismiss` action. `us_recalls.restore` brings it back, and `us_recalls.get_matches` returns the full list.

## Automation example

```yaml
triggers:
  - trigger: event
    event_type: us_recalls_match_found
actions:
  - action: notify.notify
    data:
      title: "Recall: {{ trigger.event.data.item_name }}"
      message: "{{ trigger.event.data.title }} {{ trigger.event.data.url }}"
```

The event fires once per recall and item.

## Sources

| Source | Covers | Checked |
|---|---|---|
| [CPSC recall API](https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information) | Household products, last 10 years | Every 12 hours |
| [FDA recalls page](https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts) | Publicly announced food, drug, device, cosmetic and pet recalls | Every 12 hours |
| FDA recalls RSS feed | The newest FDA announcements | Every hour |
| [openFDA](https://open.fda.gov/apis/) | Food and drug enforcement reports, last 180 days | Every 24 hours |

**Not covered:** vehicles, tires and car seats (NHTSA), and meat, poultry and processed egg products (USDA).

The FDA recalls page data is not a documented API and may change. If that happens, a repair notice tells you.

## License

MIT
