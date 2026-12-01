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

import html
import json
import os
import random
from datetime import date
from urllib.parse import quote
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
    return unique_lots, total_items, color_ids, data


def get_color_names(color_ids):
    all_colors = get_api_data("colors")
    if not isinstance(all_colors, list):
        raise RuntimeError("BrickLink colors data was not a list.")
    name_lookup = {c["color_id"]: c["color_name"] for c in all_colors}
    return [
        {
            "id": cid,
            "name": name_lookup.get(cid, f"Color {cid}"),
            "imagePart": 3001 if cid in (95, 241) else 3005,
        }
        for cid in color_ids
    ]


def build_inventory_insights(inventory, colors_in_stock):
    """Build compact public-facing summaries from active inventory records."""
    type_counts = {"parts": 0, "minifigures": 0, "sets": 0, "other": 0}
    item_type_values = sorted({str((lot.get("item") or {}).get("type", "")) for lot in inventory})
    print(f"[BrickLink] inventory item types: {item_type_values}")
    type_quantities = {"parts": 0, "minifigures": 0, "sets": 0, "other": 0}
    color_summary = {}
    color_name_lookup = {color["id"]: color["name"] for color in colors_in_stock}
    low_stock_lots = 0
    part_candidates, minifig_candidates = [], []

    for lot in inventory:
        item = lot.get("item") or {}
        raw_type = str(item.get("type", "")).upper()
        item_type = {"PART": "P", "MINIFIG": "M", "SET": "S", "BOOK": "B", "GEAR": "G"}.get(raw_type, raw_type)
        quantity = int(lot.get("quantity", 0) or 0)
        color_id = lot.get("color_id")
        if quantity <= 2:
            low_stock_lots += 1

        bucket = "parts" if item_type == "P" else "minifigures" if item_type == "M" else "sets" if item_type == "S" else "other"
        type_counts[bucket] += 1
        type_quantities[bucket] += quantity

        if color_id not in (None, 0):
            entry = color_summary.setdefault(str(color_id), {"lots": 0, "quantity": 0})
            entry["lots"] += 1
            entry["quantity"] += quantity

        if item_type in ("P", "M") and item.get("no") and color_id is not None:
            candidate = {
                "type": item_type,
                "number": str(item["no"]),
                "name": html.unescape(item.get("name") or str(item["no"])),
                "colorId": color_id,
                "colorName": color_name_lookup.get(color_id, ""),
                "quantity": quantity,
                "imageUrl": f"https://img.bricklink.com/ItemImage/{item_type}N/{color_id}/{quote(str(item['no']), safe='')}.png",
            }
            (part_candidates if item_type == "P" else minifig_candidates).append(candidate)

    # A date-seeded selection gives every visitor the same daily discoveries.
    today = date.today().isoformat()
    rng = random.Random(today)
    rng.shuffle(part_candidates)
    rng.shuffle(minifig_candidates)
    featured = part_candidates[:4] + minifig_candidates[:2]

    colors = []
    for color in colors_in_stock:
        totals = color_summary.get(str(color["id"]), {"lots": 0, "quantity": 0})
        colors.append({
            **color,
            "lots": totals["lots"],
            "quantity": totals["quantity"],
        })

    return {
        "inventoryBreakdown": {
            "parts": {"lots": type_counts["parts"], "quantity": type_quantities["parts"]},
            "minifigures": {"lots": type_counts["minifigures"], "quantity": type_quantities["minifigures"]},
            "sets": {"lots": type_counts["sets"], "quantity": type_quantities["sets"]},
            "other": {"lots": type_counts["other"], "quantity": type_quantities["other"]},
        },
        "lowStockLots": low_stock_lots,
        "featuredItems": featured,
        "colorsInStock": colors,
    }


def get_feedback_received_count():
    data = get_api_data("feedback", params={"direction": "in"})
    if not isinstance(data, list):
        raise RuntimeError("BrickLink feedback data was not a list.")
    return len(data)


def main():
    config_path = os.path.join(os.path.dirname(__file__), "site-config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    unique_lots, total_items, color_ids, inventory = get_inventory_stats()
    feedback_received = get_feedback_received_count()
    colors_in_stock = get_color_names(color_ids)
    insights = build_inventory_insights(inventory, colors_in_stock)

    config["stats"] = {
        "uniqueLots": unique_lots,
        "totalItems": total_items,
        "feedbackReceived": feedback_received,
        "lastUpdated": date.today().isoformat(),
    }
    config.update(insights)

    history = config.get("statsHistory", [])
    snapshot = {
        "date": date.today().isoformat(),
        "uniqueLots": unique_lots,
        "totalItems": total_items,
    }
    if not history or history[-1].get("date") != snapshot["date"]:
        history.append(snapshot)
    else:
        history[-1] = snapshot
    config["statsHistory"] = history[-90:]

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    print(f"Updated stats: {config['stats']}")
    print(f"Colors in stock: {len(colors_in_stock)}")


if __name__ == "__main__":
    main()

# Diagnostic workflow trigger commit: run the updater after diagnostic changes.

# Refresh automated inventory data after type normalization.
