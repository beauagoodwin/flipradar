"""Opt-in retailer email metadata intake. No retailer requests or sales API calls."""
import csv
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def cached_rows(root, today):
    """Only the same local reviewed sales inputs used by the stock monitor."""
    import monitor as m
    from research_worker import merge_cache
    rows = []
    try:
        with (root / "sales.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        pass
    for file in ("sku_sales.json", "compsniper_sales.json"):
        try:
            data = json.loads((root / file).read_text())
            incoming = data["items"]
            if file == "compsniper_sales.json":
                if data.get("schema_version") != 1:
                    continue
                incoming = merge_cache([], incoming, today)
            rows += m.sales_feed_rows(incoming, allow_floor=file == "compsniper_sales.json")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return rows

def ingest(payload, watch, state, now, settings):
    """Trust only exact locked listing IDs; never accept price, stock or sale claims."""
    import monitor as m
    rows = json.loads(payload)
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError("Expected at most 20 notice records")
    locked = {p["id"]: p for p in watch["products"] if p.get("native_restock_email") is True}
    ledger = state.setdefault("native_restock_notices", {})
    accepted = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"listing_id", "observed_at", "notice_id"}:
            continue
        if not isinstance(row["listing_id"], str) or row["listing_id"] not in locked:
            continue
        if not isinstance(row["notice_id"], str) or not re.fullmatch(r"[a-f0-9]{64}", row["notice_id"]):
            continue
        stamp = m.timestamp(row["observed_at"])
        if stamp is None or not 0 <= now.timestamp() - stamp <= settings["stock_fresh_minutes"] * 60:
            continue
        old = ledger.get(row["listing_id"], {})
        if stamp <= old.get("observed_at", 0):
            continue
        ledger[row["listing_id"]] = {"observed_at": stamp, "notice_id": row["notice_id"]}
        accepted += 1
    for key in list(ledger):
        if key not in locked or now.timestamp() - ledger[key]["observed_at"] > 30 * 86400:
            del ledger[key]
    return accepted

def fresh_notice(p, state, now, settings):
    stamp = state.get("native_restock_notices", {}).get(p["id"], {}).get("observed_at")
    return bool(isinstance(stamp, (int, float)) and 0 <= now.timestamp() - stamp <= settings["stock_fresh_minutes"] * 60)

def max_landed(comps, p, settings, today):
    """Maximum total checkout cost (tax and inbound freight included), rounded down."""
    import monitor as m
    if not m.demand_passes(comps, settings, today):
        return None
    prices = sorted(x["gross_usd"] for x in comps)
    keep = 1 - settings["ebay_fee"] * (1 + settings["buyer_tax_estimate"]) - settings["reserve_rate"]
    expense = max(p["outbound"], settings["min_outbound_shipping"]) + settings["packing"] + settings["fixed_fee"]
    available = prices[(len(prices)-1)//4] * (1-settings["price_haircut"]) * keep - expense
    cap = min(settings["max_unit_cost"], settings["budget"], available-settings["min_profit"],
              available/(1+settings["min_roi"]))
    return math.floor(cap*100)/100 if cap >= 0.01 else None

def evaluate(watch, state, rows, now, settings, dry=False):
    """No cue without recent actual sales and a feasible cost. Never sets in_stock."""
    import monitor as m
    sent = state.setdefault("native_restock_sent", {})
    count = delivered = errors = 0
    for p in watch["products"]:
        if not p.get("native_restock_email") or not fresh_notice(p, state, now, settings):
            continue
        count += 1
        comps = m.sales_details(p, rows, settings, now.date())
        cap = max_landed(comps, p, settings, now.date())
        notice = state["native_restock_notices"][p["id"]]
        if cap is None or dry or not settings.get("alert_native_restock_cues", True):
            continue
        old = sent.get(p["id"], {})
        if old.get("notice_id") == notice["notice_id"] or not m.cooldown_ready(old.get("at", 0),now,settings):
            continue
        fields = [
            {"name":"Retailer reports restock","value":f"[{m.safe_label(p['retailer'])} — open product]({p['url']})\nSeller, current availability and checkout cost NOT verified.","inline":False},
            {"name":"Price ceiling • quantity 1","value":f"**${cap:.2f} total** including tax + delivery. Do not buy above this ceiling or the watchlist item-price limit.","inline":False},
            {"name":"Completed demand","value":f"**{m.recent_count(comps,settings,now.date())}** / 14d · **{len(comps)}** / 60d\n"+" • ".join(f"[${x['gross_usd']:.2f}]({x['source_url']})" for x in comps[:4]),"inline":False},
        ]
        if m.discord("🟡 Retailer restock cue | "+m.safe_label(p["name"]),
                     "**CHECK ONLY — not a verified profitable opportunity.**\nRetailer email may be delayed. Recheck seller, stock, price and checkout delivery.",fields,0xF5B942):
            sent[p["id"]] = {"notice_id":notice["notice_id"],"at":now.timestamp()}
            delivered += 1
        else:
            errors += 1
    return count, delivered, errors
