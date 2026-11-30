"""
update_stats.py
----------------
Pulls current store stats from the BrickLink API and writes them into
site-config.json, WITHOUT touching the "announcement" section.

Diagnostic version:
- Logs HTTP status and safe response-shape details (never credentials).
- Fails loudly if BrickLink returns an unexpected response structure.
- Refuses to overwrite existing stats when inventory unexpectedly returns
  an empty list, so an API/account/permission issue cannot silently publish 0s.
"""

import json
import os
from datetime import date
from requests_oauthlib import OAuth1Session

CONSUMER_KEY = os.environ["BL_CONSUMER_KEY"]
CONSUMER_SECRET = os.environ["BL_CONSUMER_SECRET"]
TOKEN_VALUE = os.environ["BL_TOKEN_VALUE"]
TOKEN_SECRET = os.environ["BL_TOKEN_SECRET"]
STORE_USERNAME = os.environ["BL_USERNAME"]

BASE_URL = "https://api.bricklink.com/api/store/v1"

session = OAuth1Session(
    CONSUMER_KEY,
    client_secret=CONSUMER_SECRET,
    resource_owner_key=TOKEN_VALUE,
    resource_owner_secret=TOKEN_SECRET,
)


def get_api_data(endpoint, params=None):
    """Request an endpoint and validate/log its response without exposing it."""
    url = f"{BASE_URL}/{endpoint}"
    resp = session.get(url, params=params, timeout=30)
    print(f"[BrickLink] GET /{endpoint}: HTTP {resp.status_code}")
    print(f"[BrickLink] /{endpoint} content-type: {resp.headers.get('Content-Type', 'missing')}")
    resp.raise_for_status()

    try:
        payload = resp.json()
    except ValueError as exc:
        print(f"[BrickLink] /{endpoint} returned non-JSON content.")
        raise RuntimeError(f"BrickLink /{endpoint} did not return JSON.") from exc

    if not isinstance(payload, dict):
        print(f"[BrickLink] /{endpoint} top-level JSON type: {type(payload).__name__}")
        raise RuntimeError(f"Unexpected JSON structure from BrickLink /{endpoint}.")

    print(f"[BrickLink] /{endpoint} top-level keys: {sorted(payload.keys())}")
    if "meta" in payload and isinstance(payload["meta"], dict):
        meta = payload["meta"]
        # Only print safe diagnostic fields; never dump the full response.
        print(
            f"[BrickLink] /{endpoint} meta: "
            f"message={meta.get('message')!r}, description={meta.get('description')!r}"
        )

    if "data" not in payload:
        raise RuntimeError(f"BrickLink /{endpoint} response is missing the 'data' field.")

    data = payload["data"]
    print(f"[BrickLink] /{endpoint} data type: {type(data).__name__}")
    if isinstance(data, list):
        print(f"[BrickLink] /{endpoint} record count: {len(data)}")
    elif isinstance(data, dict):
        print(f"[BrickLink] /{endpoint} data keys: {sorted(data.keys())}")
    else:
        raise RuntimeError(f"Unexpected 'data' type from BrickLink /{endpoint}.")

    return data


def get_inventory_stats():
    data = get_api_data("inventories", params={"status": "Y"})
    if not isinstance(data, list):
        raise RuntimeError("BrickLink inventory data was not a list.")
    if not data:
        raise RuntimeError(
            "BrickLink returned an empty active inventory. Existing site statistics "
            "were preserved; investigate API account access, permissions, and request parameters."
        )

    unique_lots = len(data)
    total_items = sum(int(lot.get("quantity", 0)) for lot in data)
    color_ids = sorted({
        lot.get("color_id") for lot in data
        if lot.get("color_id") not in (None, 0)
    })
    return unique_lots, total_items, color_ids


def get_color_names(color_ids):
    all_colors = get_api_data("colors")
    if not isinstance(all_colors, list):
        raise RuntimeError("BrickLink colors data was not a list.")
    name_lookup = {c["color_id"]: c["color_name"] for c in all_colors}
    return [
        {"id": cid, "name": name_lookup.get(cid, f"Color {cid}")}
        for cid in color_ids
    ]


def get_feedback_received_count():
    data = get_api_data("feedback", params={"direction": "in"})
    if not isinstance(data, list):
        raise RuntimeError("BrickLink feedback data was not a list.")
    return len(data)


def main():
    config_path = os.path.join(os.path.dirname(__file__), "site-config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    unique_lots, total_items, color_ids = get_inventory_stats()
    feedback_received = get_feedback_received_count()
    colors_in_stock = get_color_names(color_ids)

    config["stats"] = {
        "uniqueLots": unique_lots,
        "totalItems": total_items,
        "feedbackReceived": feedback_received,
        "lastUpdated": date.today().isoformat(),
    }
    config["colorsInStock"] = colors_in_stock

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    print(f"Updated stats: {config['stats']}")
    print(f"Colors in stock: {len(colors_in_stock)}")


if __name__ == "__main__":
    main()

# Diagnostic workflow trigger commit: run the updater after diagnostic changes.
