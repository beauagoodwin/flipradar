#!/usr/bin/env python3
"""FlipRadar: conservative stock signals, manually verified sale comps, Discord alerts."""
import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import statistics
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser

AGENT = "FlipRadar/1.0 (low-frequency public product availability monitor)"
ROOT = Path(__file__).resolve().parent
MAX_BYTES = 3_000_000
PAUSE = ("taking a short pause on new orders", "we are not accepting online orders",
         "online orders are temporarily paused", "sold out online due to overwhelming demand")

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

OPENER = build_opener(NoRedirect())

class ProductParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.jsonld = []
        self.text = []
        self.script = False
        self.json_script = False
        self.style = False
        self.buf = []
    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.script = True
            self.json_script = dict(attrs).get("type", "").lower() == "application/ld+json"
            self.buf = []
        if tag == "style":
            self.style = True
    def handle_endtag(self, tag):
        if tag == "script":
            if self.json_script:
                try: self.jsonld.append(json.loads("".join(self.buf)))
                except (ValueError, TypeError): pass
            self.script = self.json_script = False
        if tag == "style":
            self.style = False
    def handle_data(self, data):
        if self.json_script: self.buf.append(data)
        elif not self.script and not self.style: self.text.append(data)

def norm(s):
    return " ".join(re.findall(r"[a-z0-9]+", str(s).lower()))

def nodes(obj):
    if isinstance(obj, list):
        for child in obj: yield from nodes(child)
    elif isinstance(obj, dict):
        yield obj
        for value in obj.values():
            if isinstance(value, (dict, list)): yield from nodes(value)

def has_type(obj, name):
    t = obj.get("@type", [])
    t = t if isinstance(t, list) else [t]
    return any(str(x).split("/")[-1] == name for x in t)

def as_list(x):
    return x if isinstance(x, list) else [x] if isinstance(x, dict) else []

def money(value):
    try:
        n = float(str(value).replace(",", ""))
        return n if math.isfinite(n) and n > 0 else None
    except (TypeError, ValueError): return None

def parse_page(html, product):
    parser = ProductParser()
    parser.feed(html)
    text = " ".join(" ".join(parser.text).lower().split())
    if any(phrase in text for phrase in PAUSE):
        return {"stock":"unavailable","reason":"Retailer has paused online orders"}
    # Only evaluate the target product; never match accessories, unrelated variants or recommendations.
    target = norm(product["name"])
    matching = [n for doc in parser.jsonld for n in nodes(doc)
                if has_type(n, "Product") and norm(n.get("name","")) == target]
    if not matching:
        return {"stock":"unknown","reason":"No exact product JSON-LD match"}
    offers = []
    for n in matching:
        offers += as_list(n.get("offers"))
    if not offers:
        return {"stock":"unknown","reason":"No structured offers"}
    positive, negative, uncertain = [], 0, 0
    for offer in offers:
        avail = str(offer.get("availability","")).rstrip("/").split("/")[-1]
        if avail in ("OutOfStock","SoldOut","Discontinued","PreOrder","BackOrder","InStoreOnly"):
            negative += 1
        elif avail == "InStock" and offer.get("priceCurrency") == "USD" and not has_type(offer,"AggregateOffer"):
            price = money(offer.get("price"))
            if price: positive.append(price)
            else: uncertain += 1
        else:
            uncertain += 1
    if positive and not uncertain and len(set(positive)) == 1:
        return {"stock":"in_stock","price":positive[0],"reason":"Exact product structured USD offer; verify checkout and variant"}
    if negative == len(offers):
        return {"stock":"unavailable","reason":"Offers unavailable"}
    return {"stock":"unknown","reason":"Ambiguous currency, variants, pricing, or availability"}

class Fetcher:
    def __init__(self):
        self.robots = {}
        self.last = {}
        self.blocked = set()
    def get(self, url):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only credential-free HTTPS URLs allowed")
        host = parsed.netloc
        if host in self.blocked: raise ValueError("Host blocked earlier in this run")
        spacing = 1.2
        if host in self.robots and self.robots[host]:
            rp = self.robots[host]
            delay = rp.crawl_delay("FlipRadar") or rp.crawl_delay("*") or 0
            rate = rp.request_rate("FlipRadar") or rp.request_rate("*")
            spacing = max(spacing, delay, rate.seconds/rate.requests if rate and rate.requests else 0)
        if spacing > 10: raise ValueError("Host crawl interval exceeds run budget")
        time.sleep(max(0, spacing - (time.monotonic() - self.last.get(host, 0))))
        self.last[host] = time.monotonic()
        try:
            with OPENER.open(Request(url, headers={"User-Agent":AGENT}), timeout=7) as res:
                raw = res.read(MAX_BYTES+1)
                if len(raw)>MAX_BYTES: raise ValueError("Response too large")
                return raw.decode(res.headers.get_content_charset() or "utf-8", "replace")
        except HTTPError as e:
            if e.code in (401,403,429,503): self.blocked.add(host)
            raise
    def check(self, product):
        url = product["url"]
        p = urlsplit(url)
        host = p.netloc
        try:
            if host not in self.robots:
                rp = RobotFileParser()
                robots_url = f"{p.scheme}://{host}/robots.txt"
                try:
                    rp.parse(self.get(robots_url).splitlines())
                    self.robots[host] = rp
                except HTTPError as e:
                    # Conservative: a missing or inaccessible robots policy is not permission.
                    self.robots[host] = None
                except Exception:
                    self.robots[host] = None
            rp = self.robots[host]
            if rp is None or not rp.can_fetch("FlipRadar", url):
                return {"stock":"unknown","reason":"Robots policy unavailable or path disallowed"}
            return parse_page(self.get(url), product)
        except Exception as e:
            return {"stock":"unknown","reason":f"Fetch unavailable ({type(e).__name__})"}

def sold_link(p):
    return "https://www.ebay.com/sch/i.html?" + urlencode({"_nkw":p["search"],"LH_Sold":1,"LH_Complete":1})

def sales_for(p, rows, settings, today):
    valid = {}
    for row in rows:
        if row.get("product_id") != p["id"]: continue
        try:
            day = dt.date.fromisoformat(row["sold_date"])
            age = (today-day).days
            price = money(row["gross_usd"])
            url = urlsplit(row["source_url"])
            if (0 <= age < settings["sales_days"] and price and row["sale_id"].strip()
                and url.scheme == "https" and url.hostname in ("ebay.com","www.ebay.com")):
                valid[row["sale_id"]] = price
        except (ValueError, KeyError, TypeError): continue
    return sorted(valid.values())

def economics(p, retail, sales, s):
    landed = retail*(1+s["purchase_tax"]) + p["inbound"]
    expense = p["outbound"] + s["packing"] + s["fixed_fee"]
    keep = 1 - s["ebay_fee"]*(1+s["buyer_tax_estimate"]) - s["reserve_rate"]
    target = max(s["min_profit"], s["min_roi"]*landed)
    required = (landed + expense + target) / (keep * (1-s["price_haircut"]))
    eligible = retail <= p["max_price"] and landed <= s["max_unit_cost"] and landed <= s["budget"]
    result = {"landed":round(landed,2), "required_comp":round(math.ceil(required*100)/100,2),
              "sales_count":len(sales), "eligible":eligible,
              "max_qty":min(s["max_quantity"], math.floor(s["budget"]/landed))}
    if len(sales) >= s["min_sales"]:
        # Lower quartile (observed order statistic), additional price haircut.
        comp = sales[(len(sales)-1)//4]
        sale = comp*(1-s["price_haircut"])
        profit = sale*keep - landed - expense
        result.update({"conservative_comp":round(comp,2),"sale_estimate":round(sale,2),
                       "profit":round(profit,2),"roi":round(profit/landed,4),
                       "profitable":eligible and profit >= s["min_profit"] and profit/landed >= s["min_roi"]})
    return result

def notification_kind(stock, econ, settings):
    if stock != "in_stock" or not econ.get("eligible"): return None
    if econ.get("profitable"): return "qualified"
    if econ["sales_count"] < settings["min_sales"] and settings["alert_unverified_restock"]:
        return "research"
    return None

def discord(title, description, fields=None, color=0xB5E853):
    url = os.environ.get("DISCORD_WEBHOOK_URL","")
    if not url: return False
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != "discord.com" or
        not re.fullmatch(r"/api/webhooks/[0-9]+/[A-Za-z0-9_-]+", parsed.path) or parsed.query or parsed.fragment):
        print("Discord secret is not a supported webhook URL",file=sys.stderr); return False
    payload = {"username":"FlipRadar","allowed_mentions":{"parse":[]},
               "embeds":[{"title":title[:256],"description":description[:4096],"color":color,
                          "fields":fields or [],"footer":{"text":"Signal only — no automated purchasing. Verify checkout."}}]}
    try:
        with OPENER.open(Request(url,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json","User-Agent":AGENT},method="POST"),timeout=10) as res:
            return 200 <= res.status < 300
    except Exception as e:
        # Never print exception messages or request URLs because they can contain the webhook token.
        print(f"Discord delivery failed ({type(e).__name__})",file=sys.stderr)
        return False

def notify(p, result, kind):
    e=result["economics"]
    fields=[{"name":"Retail","value":f"${result['price']:.2f}","inline":True},
            {"name":"Landed cost estimate","value":f"${e['landed']:.2f}","inline":True},
            {"name":"Recent matching sales","value":str(e["sales_count"]),"inline":True}]
    if kind=="qualified":
        fields += [{"name":"Estimated net profit","value":f"${e['profit']:.2f}","inline":True},
                   {"name":"Estimated ROI","value":f"{e['roi']*100:.0f}%","inline":True}]
        title="FLIP CANDIDATE: "+p["name"]
        color=0x9BE759
    else:
        fields += [{"name":"Minimum comparable sold price needed","value":f"${e['required_comp']:.2f} (incl. buyer-paid postage)","inline":False}]
        title="RESTOCK — RESEARCH ONLY: "+p["name"]
        color=0xF5B942
    desc=("[Retail product]("+p["url"]+") · [eBay completed listings]("+sold_link(p)+")\n"
          +("Recent sale inputs meet filters; prices can change." if kind=="qualified" else
            "Not a verified profitable flip. Check matching sold listings and actual shipping before buying."))
    return discord(title,desc,fields,color)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--test-alert",action="store_true")
    ap.add_argument("--dry-run",action="store_true")
    args=ap.parse_args()
    if args.test_alert:
        if not discord("FlipRadar is connected","Test message only. No real opportunity, no purchase."): return 1
        print("Discord test delivered."); return 0
    config=json.loads((ROOT/"config.json").read_text())
    settings=config["limits"]
    with (ROOT/"sales.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    state_path=ROOT/".flipradar"/"state.json"
    try: state=json.loads(state_path.read_text())
    except (OSError,ValueError): state={}
    now=dt.datetime.now(dt.timezone.utc)
    fetcher=Fetcher()
    results=[]
    for p in config["products"]:
        r={"id":p["id"],"name":p["name"],"url":p["url"],**fetcher.check(p)}
        prev=state.get(p["id"],{})
        if r["stock"]=="in_stock":
            r["economics"]=economics(p,r["price"],sales_for(p,rows,settings,now.date()),settings)
        kind=notification_kind(r["stock"],r.get("economics",{}),settings)
        signature=f"{kind}:{r.get('price')}"
        if kind and prev.get("signature") != signature:
            r["alert"]="dry run" if args.dry_run else "sent" if notify(p,r,kind) else "not sent"
            if r["alert"]=="sent": state[p["id"]]={"signature":signature}
        elif r["stock"]=="unavailable" or (r["stock"]=="in_stock" and not kind):
            state.pop(p["id"],None)
        results.append(r)
        print(f"{p['name']}: {r['stock']} — {r['reason']}")
    report={"checked_at":now.isoformat(),"products":results}
    (ROOT/"report.json").write_text(json.dumps(report,indent=2))
    lines=["# FlipRadar scan", f"Checked: {now.isoformat()}", "",
           "| Product | Stock signal | Retail | Net profit estimate | Notes |", "|---|---|---:|---:|---|"]
    for r in results:
        price=f"${r['price']:.2f}" if "price" in r else "—"
        e=r.get("economics", {})
        profit=f"${e['profit']:.2f}" if "profit" in e else "Unverified"
        lines.append(f"| [{r['name']}]({r['url']}) | {r['stock']} | {price} | {profit} | {r['reason']} |")
    lines.append("\nOnly structured stock signals and user-confirmed comparable completed sales are used. Unknown is not in stock.")
    (ROOT/"report.md").write_text("\n".join(lines)+"\n")
    if not args.dry_run:
        state_path.parent.mkdir(exist_ok=True)
        state_path.write_text(json.dumps(state))
    return 0

if __name__=="__main__": sys.exit(main())
