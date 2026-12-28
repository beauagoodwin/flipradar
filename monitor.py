#!/usr/bin/env python3
"""FlipRadar: conservative stock signals, manually verified sale comps, Discord alerts."""
import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlencode, urljoin, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo
from collections import Counter
from sku_monitor import brand_ok, seller_ok, poll_shopify, shopify_signal, catalog_source_ok, locked_matches, cooldown_ready

AGENT = "Agent/FlipRadar (low-frequency public availability monitor)"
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
        self.jsonld, self.text, self.headings, self.links, self.meta = [], [], [], [], {}
        self.stock, self.variations = [], []
        self.script = self.json_script = self.style = self.heading = False
        self.buf, self.hbuf = [], []
        self.link, self.linkbuf = None, []
        self.canonical = None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.script = True
            self.json_script = a.get("type","").lower() == "application/ld+json"
            self.buf = []
        if tag == "style": self.style = True
        if tag == "h1":
            self.heading = True
            self.hbuf = []
        if tag == "meta":
            key=a.get("property") or a.get("itemprop") or a.get("name")
            if key and a.get("content"): self.meta[key.lower()]=a["content"]
        if tag == "link" and a.get("rel") == "canonical": self.canonical=a.get("href")
        if tag == "a": self.link=a.get("href"); self.linkbuf=[]
        if tag in ("p","span","div"):
            classes=set(a.get("class","").split())
            if "stock" in classes:
                if "out-of-stock" in classes: self.stock.append("OutOfStock")
                if "in-stock" in classes: self.stock.append("InStock")
        if tag == "form" and "variations_form" in a.get("class","") and a.get("data-product_variations"):
            try:
                vs=json.loads(a["data-product_variations"])
                if isinstance(vs,list): self.variations.extend(vs)
            except (ValueError,TypeError): pass
    def handle_endtag(self, tag):
        if tag == "script":
            if self.json_script:
                try: self.jsonld.append(json.loads("".join(self.buf)))
                except (ValueError, TypeError): pass
            self.script = self.json_script = False
        if tag == "style": self.style = False
        if tag == "h1" and self.heading:
            self.headings.append(" ".join(self.hbuf)); self.heading=False
        if tag == "a" and self.link:
            self.links.append((self.link," ".join(self.linkbuf)))
            self.link=None
    def handle_data(self, data):
        if self.json_script: self.buf.append(data)
        elif not self.script and not self.style:
            self.text.append(data)
            if self.heading: self.hbuf.append(data)
            if self.link: self.linkbuf.append(data)

def norm(s):
    return " ".join(re.findall(r"[a-z0-9]+", str(s).lower()))

def merchant_identity(value):
    # Ampersand and its spelled-out equivalent express the same exact name.
    return compact(str(value).replace("&"," and "))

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
    if isinstance(value,bool): return None
    try:
        n = float(str(value).replace(",", ""))
        return n if math.isfinite(n) and n > 0 else None
    except (TypeError, ValueError): return None

def compact(s):
    return norm(s).replace(" ","")

def url_identity(u):
    if not isinstance(u,str): return None
    p=urlsplit(u)
    return (p.hostname,p.path.rstrip("/")) if p.scheme=="https" and p.hostname else None

def parse_page(html, product):
    parser = ProductParser()
    parser.feed(html)
    text = " ".join(" ".join(parser.text).lower().split())
    if any(phrase in text for phrase in ("verify you are human","checking your browser before accessing","access denied","please complete the security check","verify you are a human")):
        return {"stock":"unknown","reason":"Site verification or access restriction","blocked":True}
    if any(phrase in text for phrase in PAUSE):
        return {"stock":"unavailable","reason":"Retailer has paused online orders"}
    targets={compact(product["name"]),*(compact(a) for a in product.get("aliases",[]))}
    expected=url_identity(product.get("url"))
    requested_sku=compact(product.get("sku",""))
    def exact(n):
        # Exact SKU/name or exact canonical product URL, never fuzzy substring matching.
        return (compact(n.get("name","")) in targets or
                (bool(requested_sku) and compact(n.get("sku",""))==requested_sku) or
                (expected is not None and any(url_identity(n.get(k))==expected for k in ("url","@id"))))
    matching=[n for doc in parser.jsonld for n in nodes(doc)
              if (has_type(n,"Product") or has_type(n,"ProductGroup")) and exact(n)]
    heading_match=any(compact(h) in targets for h in parser.headings)
    canonical_match=expected is not None and url_identity(parser.canonical)==expected
    product_identity=bool(matching) or (heading_match and (canonical_match or not parser.canonical))
    if product.get("brand_required") and not any(brand_ok(n.get("name","")) and (compact(n.get("name","")) in targets or (requested_sku and compact(n.get("sku",""))==requested_sku)) for n in matching) and not any(brand_ok(h) and compact(h) in targets for h in parser.headings):
        return {"stock":"unknown","reason":"Matching brand/title not established"}
    if not product_identity:
        observed=[str(n.get("name",""))[:90] for doc in parser.jsonld for n in nodes(doc) if has_type(n,"Product")][:3]
        return {"stock":"unknown","reason":"No exact product identity","diagnostic":observed or parser.headings[:1]}
    # Page-specific negative signals override contradictory offers. Limit visible text
    # to what follows the matched product heading, rather than unrelated recommendations.
    near=""
    for h in parser.headings:
        if compact(h) in targets:
            marker=" ".join(h.lower().split())
            at=text.find(marker)
            if at>=0: near=text[at:at+850]; break
    if ("out of stock, in store and online" in near or "item temporarily unavailable from supplier" in near
        or "currently unavailable" in near or "inactive product" in near or "in store only" in near):
        return {"stock":"unavailable","reason":"Product page says not available for online orders"}
    offers=[]
    for n in matching: offers+=as_list(n.get("offers"))
    positive,negative,uncertain=[],0,0
    for offer in offers:
        if product.get("first_party_only") and offer.get("seller"):
            sell=offer["seller"]
            name=sell.get("name","") if isinstance(sell,dict) else str(sell)
            if not name or merchant_identity(name)!=merchant_identity(product.get("expected_seller","")):
                return {"stock":"unknown","reason":"Offer seller does not match first-party store","diagnostic":[safe_label(name,80)]}
        avail=str(offer.get("availability","")).rstrip("/").split("/")[-1]
        if avail in ("OutOfStock","SoldOut","Discontinued","PreOrder","BackOrder","InStoreOnly"): negative+=1
        elif avail=="InStock" and offer.get("priceCurrency")=="USD" and not has_type(offer,"AggregateOffer"):
            price=money(offer.get("price"))
            if price: positive.append(price)
            else: uncertain+=1
        else: uncertain+=1
    if positive and not uncertain and len(set(positive))==1:
        return {"stock":"in_stock","price":positive[0],"reason":"Exact product structured USD offer; verify checkout and variant"}
    if offers and negative==len(offers):
        return {"stock":"unavailable","reason":"Structured offers unavailable"}
    # WooCommerce public form data is only used on first-party product pages whose
    # identity has been confirmed, and only when all purchasable variants agree on price.
    if product.get("retailer") in ("Schylling","Toys & Co.") and heading_match:
        currency=parser.meta.get("product:price:currency") or parser.meta.get("pricecurrency") or parser.meta.get("og:price:currency")
        if parser.variations and currency=="USD":
            available=[v for v in parser.variations if isinstance(v,dict) and v.get("is_in_stock") is True and v.get("is_purchasable") is True and v.get("backorders_allowed") is False]
            prices=[money(v.get("display_price")) for v in available]
            if available and all(prices) and len(set(prices))==1:
                return {"stock":"in_stock","price":prices[0],"reason":"Public product variation data; verify exact variant"}
            if not available and all(isinstance(v,dict) and v.get("is_in_stock") is False for v in parser.variations):
                return {"stock":"unavailable","reason":"Public variation data indicates out of stock"}
        # Only use explicit product-specific stock and price/currency metadata.
        if parser.stock and all(x=="OutOfStock" for x in parser.stock):
            return {"stock":"unavailable","reason":"Product stock indicator"}
        price=money(parser.meta.get("product:price:amount") or parser.meta.get("og:price:amount") or parser.meta.get("price"))
        if (not offers and parser.stock and all(x=="InStock" for x in parser.stock)
            and currency=="USD" and price):
            return {"stock":"in_stock","price":price,"reason":"Product stock and USD price metadata; verify checkout"}
    return {"stock":"unknown","reason":"No unambiguous matching USD online offer"}

class Fetcher:
    def __init__(self, state=None, now=None):
        self.robots,self.last,self.blocked={}, {}, set()
        self.state=state if state is not None else {}
        self.now=now or dt.datetime.now(dt.timezone.utc)
        self.cooldowns=self.state.setdefault("cooldowns",{})
    def ready(self,host):
        return self.cooldowns.get(host,0)<=self.now.timestamp() and host not in self.blocked
    def backoff(self,host,seconds=43200):
        self.blocked.add(host)
        self.cooldowns[host]=max(self.cooldowns.get(host,0),self.now.timestamp()+seconds)
    def get(self,url):
        parsed=urlsplit(url)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only credential-free HTTPS URLs allowed")
        host=parsed.netloc
        if not self.ready(host): raise ValueError("Host on cooldown")
        spacing=2.5
        if host in self.robots and self.robots[host]:
            rp=self.robots[host]
            delay=rp.crawl_delay("FlipRadar") or rp.crawl_delay("*") or 0
            rate=rp.request_rate("FlipRadar") or rp.request_rate("*")
            spacing=max(spacing,delay,rate.seconds/rate.requests if rate and rate.requests else 0)
        if spacing>15: raise ValueError("Host crawl interval exceeds run budget")
        time.sleep(max(0,spacing-(time.monotonic()-self.last.get(host,0))))
        self.last[host]=time.monotonic()
        try:
            with OPENER.open(Request(url,headers={"User-Agent":AGENT}),timeout=8) as res:
                raw=res.read(MAX_BYTES+1)
                if len(raw)>MAX_BYTES: raise ValueError("Response too large")
                return raw.decode(res.headers.get_content_charset() or "utf-8","replace")
        except HTTPError as e:
            if e.code in (401,403,429,503):
                retry=e.headers.get("Retry-After","")
                seconds=43200
                if retry.isdigit(): seconds=max(seconds,int(retry))
                self.backoff(host,seconds)
            raise
    def permitted(self,url):
        p=urlsplit(url);host=p.netloc
        if not self.ready(host): return False
        if host not in self.robots:
            rp=RobotFileParser()
            try:
                raw=self.get(f"{p.scheme}://{host}/robots.txt")
                if "<html" in raw[:400].lower(): raise ValueError("Non-robots response")
                rp.parse(raw.splitlines())
                self.robots[host]=rp
            except Exception:
                self.robots[host]=None
                self.backoff(host)
        rp=self.robots[host]
        return rp is not None and rp.can_fetch("FlipRadar",url)
    def check(self,product):
        url=product["url"];host=urlsplit(url).netloc
        if not self.ready(host): return {"stock":"unknown","reason":"Retailer access cooldown"}
        try:
            if not self.permitted(url):
                return {"stock":"unknown","reason":"Robots policy unavailable or path disallowed"}
            result=parse_page(self.get(url),product)
            if result.pop("blocked",False): self.backoff(host)
            return result
        except HTTPError as e:
            return {"stock":"unknown","reason":f"HTTP {e.code}; no bypass"}
        except Exception as e:
            return {"stock":"unknown","reason":f"Fetch unavailable ({type(e).__name__})"}
    def discover(self,source,known):
        if not self.permitted(source["url"]): return []
        parser=ProductParser()
        parser.feed(self.get(source["url"]))
        out={}
        for href,label in parser.links:
            url=urljoin(source["url"],href).split("?")[0].split("#")[0]
            q=urlsplit(url)
            if q.scheme!="https" or q.netloc!=urlsplit(source["url"]).netloc or not q.path.startswith(source["path_prefix"]): continue
            if url_identity(url) in known or not any(k in (url+" "+label).lower() for k in source["keywords"]): continue
            if len(q.path)>200: continue
            name=" ".join(label.split())[:90] or q.path.strip("/").split("/")[-1].replace("-"," ")
            out[url]={"name":name,"url":url,"retailer":source["retailer"]}
        return list(out.values())[:12]

def sold_link(p):
    return "https://www.ebay.com/sch/i.html?" + urlencode({"_nkw":p["search"],"LH_Sold":1,"LH_Complete":1})

def ebay_item_id(url):
    """Only a direct eBay item link, not a search, seller page or category."""
    try:
        if not https_url(url): return None
        u=urlsplit(url)
        if u.hostname not in ("ebay.com","www.ebay.com") or u.port is not None: return None
        match=re.fullmatch(r"/itm/(?:[^/]+/)?([0-9]{10,15})/?",u.path)
        return match.group(1) if match else None
    except (ValueError,TypeError): return None

def valid_comp_price(row,allow_floor=False):
    """Only trusted CompSniper actual paid item prices may be conservative gross floors."""
    return row.get("gross_includes_shipping") is True or (
        allow_floor and row.get("gross_includes_shipping") is False and
        row.get("price_basis")=="item_only_lower_bound" and row.get("source")=="compsniper")

def sales_details(p, rows, settings, today):
    """One actual completed new single-item sale per direct listing ID.
    Manual CSV rows are user-attested; approved/search feed rows are
    separately required to attest the actual completed price."""
    valid={}; conflicts=set()
    for row in rows:
        if not isinstance(row,dict) or row.get("product_id") != p.get("product_id",p["id"]): continue
        try:
            day=dt.date.fromisoformat(row["sold_date"])
            age=(today-day).days
            price=money(row["gross_usd"])
            sale_id=ebay_item_id(row["source_url"])
            if not (0 <= age < settings["sales_days"] and price and sale_id and str(row["sale_id"])==sale_id): continue
            clean={"sale_id":sale_id,"sold_date":day.isoformat(),"gross_usd":price,
                   "source_url":"https://www.ebay.com/itm/"+sale_id}
            if row.get("gross_includes_shipping") is False:
                if not valid_comp_price(row,allow_floor=True):continue
                clean["price_basis"]="item_only_lower_bound"
            if sale_id in valid and valid[sale_id]!=clean:
                old=valid[sale_id]
                if old["sold_date"]==clean["sold_date"] and bool(old.get("price_basis"))!=bool(clean.get("price_basis")):
                    full,floor=(clean,old) if old.get("price_basis") else (old,clean)
                    if full["gross_usd"]>=floor["gross_usd"]:valid[sale_id]=full
                    else:conflicts.add(sale_id)
                else:conflicts.add(sale_id)
            else:valid[sale_id]=clean
        except (ValueError,KeyError,TypeError): continue
    return sorted((r for k,r in valid.items() if k not in conflicts),key=lambda r:(-dt.date.fromisoformat(r["sold_date"]).toordinal(), r["sale_id"]))

def sales_for(p, rows, settings, today):
    return sorted(r["gross_usd"] for r in sales_details(p,rows,settings,today))

def recent_count(rows,settings,today):
    return sum(0 <= (today-dt.date.fromisoformat(r["sold_date"])).days < settings["recent_sales_days"] for r in rows)

def demand_passes(rows,settings,today):
    return len(rows)>=settings["min_sales"] and recent_count(rows,settings,today)>=settings["min_recent_sales"]

def economics(p, retail, sales, s, recent_sales=0):
    sales=sorted(sales)
    landed = (retail+p["inbound"])*(1+s["purchase_tax"])
    expense = p["outbound"] + s["packing"] + s["fixed_fee"]
    keep = 1 - s["ebay_fee"]*(1+s["buyer_tax_estimate"]) - s["reserve_rate"]
    target = max(s["min_profit"], s["min_roi"]*landed)
    required = (landed + expense + target) / (keep * (1-s["price_haircut"]))
    eligible = retail <= p["max_price"] and landed <= s["max_unit_cost"] and landed <= s["budget"]
    result = {"landed":round(landed,2), "required_comp":round(math.ceil(required*100)/100,2),
              "sales_count":len(sales), "recent_sales":recent_sales, "avg_sale":round(sum(sales)/len(sales),2) if sales else None, "eligible":eligible,
              "max_qty":min(s["max_quantity"], math.floor(s["budget"]/landed))}
    if len(sales) >= s["min_sales"] and recent_sales>=s["min_recent_sales"]:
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

def safe_label(value,limit=100):
    return re.sub(r"[\[\]`*~<>|]","",str(value))[:limit]

def notify(p,result,kind,rank=1,total=1):
    e=result["economics"]
    q=result.get("quantity",1)
    title=f"#{rank} | "+safe_label(p["name"])
    status="CHECK STOCK — price lead, not confirmed available" if kind=="sales-lead" else "STOCK SIGNAL — confirm checkout"
    desc=f"**+${e['profit']:.2f} estimated net profit  •  {e['roi']*100:.0f}% ROI**\n{status}"
    fields=[
        {"name":"🛒 Purchase plan","value":f"[{safe_label(p['retailer'],50)} — ${result['price']:.2f} each]({p['url']})\nBuy **{q}** • Sell as **one listing**\nTotal landed: **${e['landed']:.2f}**","inline":False},
        {"name":"💰 Resale economics","value":f"Average sold: ${e['avg_sale']:.2f}\nConservative resale revenue: **${e['sale_estimate']:.2f}**\nUnknown shipping revenue excluded; net deducts estimated costs.","inline":False},
        {"name":"📊 Verified demand","value":f"**{e['recent_sales']}** sold / 14 days\n**{e['sales_count']}** sold / 60 days","inline":False}]
    evidence=result.get("sales",[])[:4]
    if evidence:
        fields.append({"name":"🔎 Completed sales • tap to verify","value":"\n".join(f"• [${x['gross_usd']:.2f} — {x['sold_date']}]({x['source_url']})"+(" (item only)" if x.get("price_basis") else "") for x in evidence),"inline":False})
    return discord(title,desc,fields,0xF5B942 if kind=="sales-lead" else 0x9BE759)

def now_utc():
    return dt.datetime.now(dt.timezone.utc)

def timestamp(value):
    try:
        d=dt.datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return d.timestamp() if d.tzinfo else None
    except (ValueError,TypeError): return None

def https_url(value):
    try:
        u=urlsplit(value)
        return u.scheme=="https" and bool(u.hostname) and not u.username and not u.password
    except (TypeError,ValueError): return False

def read_feed(kind):
    """Read only an explicitly configured, licensed, public-product-data feed.
    The optional bearer token goes to its exact endpoint; redirects disabled.
    Never expose a secret URL, response body or token in logs."""
    url=os.environ.get("APPROVED_"+kind+"_FEED_URL","")
    token=os.environ.get("APPROVED_"+kind+"_FEED_TOKEN","")
    if not url: return [],"not configured"
    if not https_url(url): return [],"invalid feed endpoint"
    headers={"User-Agent":AGENT,"Accept":"application/json"}
    if token: headers["Authorization"]="Bearer "+token
    try:
        with OPENER.open(Request(url,headers=headers),timeout=12) as r:
            raw=r.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES: raise ValueError("too large")
        obj=json.loads(raw)
        rows=obj.get("items")
        if not isinstance(rows,list): raise ValueError("invalid schema")
        return rows[:5000],"available"
    except Exception as e:
        return [],"unavailable ("+type(e).__name__+")"

def retail_row(row,product,now,settings):
    if not isinstance(row,dict) or row.get("listing_id")!=product["id"]: return None
    if row.get("product_id")!=product.get("product_id",product["id"]): return None
    if row.get("url")!=product["url"] or row.get("currency")!="USD": return None
    if product.get("first_party_only") and not seller_ok(row,product): return None
    observed=timestamp(row.get("observed_at"))
    if observed is None or not (-60 <= now.timestamp()-observed <= settings["stock_fresh_minutes"]*60): return None
    if row.get("seller_verified") is not True or row.get("ships_to_us") is not True: return None
    if row.get("stock")=="unavailable":
        return {"stock":"unavailable","reason":"Approved retail feed reports unavailable","checked_at":observed}
    price=money(row.get("price"))
    inbound=nonnegative(row.get("shipping_usd"))
    if product.get("first_party_only") and inbound is None:return None
    if row.get("stock")=="in_stock" and price:
        return {"stock":"in_stock","reason":"Approved first-party retail feed; verify storefront checkout","price":price,"checked_at":observed,"inbound":inbound if inbound is not None else product["inbound"]}
    return None

def sales_feed_rows(rows,allow_floor=False):
    # Feed provider must attest exact comparable sale, single new item
    # and actual completed price inclusive of buyer-paid shipping.
    return [r for r in rows if isinstance(r,dict) and r.get("verified") is True and
            r.get("condition")=="new" and type(r.get("quantity")) is int and r.get("quantity")==1 and r.get("completed") is True and
            r.get("currency")=="USD" and valid_comp_price(r,allow_floor)]

def choose_best(results,settings):
    """Choose the cheapest eligible listing for each exact product across stores."""
    best={}
    for r in results:
        kind=notification_kind(r["stock"],r.get("economics",{}),settings)
        if not kind: continue
        pid=r["product_id"];old=best.get(pid)
        score=(kind!="qualified",r["economics"]["landed"],r["id"])
        if old is None or score<old[0]: best[pid]=(score,r,kind)
    return sorted([(r,kind) for _,r,kind in best.values()],
                  key=lambda pair:(-pair[0]["economics"].get("profit",0),-pair[0]["economics"].get("recent_sales",0),-pair[0]["economics"].get("sales_count",0),pair[0]["economics"]["landed"]))

def needs_alert(prev,r,kind,settings):
    if not prev or prev.get("kind")!=kind: return True
    old=prev.get("landed")
    if not isinstance(old,(int,float)) or old<=0: return True
    return r["economics"]["landed"] <= old*(1-settings["price_drop_realert"])

def direct_retail_url(value):
    """Allow known retailer item routes; reject search/category/home pages.
    This is a structural guard, not proof that the page is live."""
    try:
        if not https_url(value) or len(value)>500 or any(x in value for x in ("(",")","<",">"," ","\n","\r")): return False
        u=urlsplit(value)
        if u.port is not None or u.fragment: return False
        host=(u.hostname or "").removeprefix("www.")
        path=u.path.rstrip("/")
        q=parse_qs(u.query)
        if host=="target.com": return bool(re.fullmatch(r"/p/(?:[^/]+/)?-/A-[0-9]+",path))
        if host=="walmart.com": return bool(re.fullmatch(r"/ip/(?:[^/]+/)?[0-9]+",path))
        if host=="macys.com": return bool(re.fullmatch(r"/shop/product/[^/]+",path) and len(q.get("ID",[]))==1 and q["ID"][0].isdigit())
        if host=="barnesandnoble.com": return bool(re.fullmatch(r"/w/[^/]+/[0-9]+",path))
        if host=="fivebelow.com": return bool(re.fullmatch(r"/products/[^/]+",path))
        if host in ("schylling.com","toysandco.com"): return bool(re.fullmatch(r"/product/[^/]+",path))
        if host=="shop.jazwares.com" or host=="learningexpress.com" or host.endswith(".learningexpress.com"): return bool(re.fullmatch(r"/products/[^/]+",path))
        if host=="cvs.com":return bool(re.fullmatch(r"/shop/[^/]+-prodid-[0-9]+",path))
        if host=="rainbowresource.com": return bool(re.fullmatch(r"/[0-9]+\.html",path))
        if host=="us.jellycat.com": return bool(re.fullmatch(r"/[a-z0-9]+(?:-[a-z0-9]+){2,}",path))
        if host=="myblueseven.com":
            try: watch=json.loads((ROOT/"watchlist.json").read_text())
            except (OSError,ValueError):return False
            return any(x.get("native_restock_email") is True and x.get("url")==value and x.get("retailer")=="Blue Seven" for x in watch.get("products",[]))
        # Newly approved Shopify stores may be added only by explicit watchlist config.
        try: watch=json.loads((ROOT/"watchlist.json").read_text())
        except (OSError,ValueError):watch={}
        return bool(re.fullmatch(r"/products/[^/]+",path) and any(catalog_source_ok(source) and urlsplit(source["url"]).hostname==u.hostname for source in watch.get("shopify_sources",[])))
    except (ValueError,TypeError): return False

def nonnegative(value):
    try:
        if isinstance(value,bool): return None
        n=float(value)
        return n if math.isfinite(n) and n>=0 else None
    except (TypeError,ValueError): return None

def research_items(data,now,settings):
    """Only price leads with recent completed-sale evidence and qualifying economics.
    Never send raw search results, unsubstantiated popularity or asking prices."""
    if not isinstance(data,dict) or data.get("schema_version")!=3: return []
    observed=timestamp(data.get("checked_at"))
    if observed is None or not (-60<=now.timestamp()-observed<=36*3600):return []
    raw=data.get("items",[])
    if not isinstance(raw,list): return []
    best={}
    today=now.date()
    for r in raw[:30]:
        if not isinstance(r,dict) or not direct_retail_url(r.get("url")):continue
        if "observed_at" in r:
            price_time=timestamp(r["observed_at"])
            if price_time is None or not (-60<=now.timestamp()-price_time<=36*3600):continue
        if not all(isinstance(r.get(k),str) and r[k].strip() for k in ("product_id","name","retailer","evidence","fulfillment_evidence")):continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,120}",r["product_id"]):continue
        if r.get("currency")!="USD" or r.get("seller_verified") is not True:continue
        if r.get("seller_type")!="first_party" or str(r.get("seller_name","")).strip().casefold()!=r["retailer"].strip().casefold() or not brand_ok(r["name"]):continue
        retail=money(r.get("retail_price")); inbound=nonnegative(r.get("inbound")); outbound=nonnegative(r.get("outbound"))
        if retail is None or inbound is None or outbound is None:continue
        if not isinstance(r.get("sales"),list): continue
        # The research producer must verify exact model/variant/condition and
        # actual paid amount, not just a sold badge or estimated postage.
        rows=[x for x in sales_feed_rows(r["sales"][:100]) if x.get("exact_match") is True]
        p={"id":r["product_id"],"product_id":r["product_id"],"name":safe_label(r["name"]),
           "retailer":safe_label(r["retailer"],50),"url":r["url"],"inbound":inbound,
           "outbound":max(outbound,settings["min_outbound_shipping"]),"max_price":settings["max_unit_cost"]}
        comps=sales_details(p,rows,settings,today)
        if not demand_passes(comps,settings,today):continue
        e=economics(p,retail,[x["gross_usd"] for x in comps],settings,recent_count(comps,settings,today))
        if not e.get("profitable"):continue
        lead={**p,"price":retail,"stock":"unknown","economics":e,"sales":comps,
              "evidence":safe_label(r["evidence"]+"; "+r["fulfillment_evidence"],350)}
        old=best.get(p["product_id"])
        if old is None or (e["profit"],e["recent_sales"],e["sales_count"])>(old["economics"]["profit"],old["economics"]["recent_sales"],old["economics"]["sales_count"]):
            best[p["product_id"]]=lead
    return sorted(best.values(),key=lambda r:(-r["economics"]["profit"],-r["economics"]["recent_sales"],-r["economics"]["sales_count"],r["economics"]["landed"]))

def merge_research_documents(documents,now,settings):
    best={}
    for doc in documents:
        for r in research_items(doc,now,settings):
            old=best.get(r["product_id"]);e=r["economics"]
            if old is None or (e["profit"],e["recent_sales"],e["sales_count"])>(old["economics"]["profit"],old["economics"]["recent_sales"],old["economics"]["sales_count"]):
                best[r["product_id"]]=r
    return sorted(best.values(),key=lambda r:(-r["economics"]["profit"],-r["economics"]["recent_sales"],-r["economics"]["sales_count"],r["economics"]["landed"]))

def health_report(results,config,feed_status,catalog_count,run_url,lead_count=0,direct_count=0,delivered=0,comp_status="not connected"):
    counts=Counter(r["stock"] for r in results)
    n=lead_count+direct_count
    title="📡 FlipRadar | System status"
    desc=f"**{n} qualifying opportunities** • {delivered} new alerts\n"+("No purchase recommended from this scan." if not n else "Review ranked alerts before buying.")
    missing=sum(r.get("demand_verified") is False or r["stock"]=="no_demand_data" for r in results)
    fields=[
        {"name":"📊 Independent stock scan","value":f"Watchlist: **{len(results)}** retailer listings\nSales evidence missing: **{missing}**\nStock signals: {counts['in_stock']} available / {counts['unavailable']} unavailable\nStock unconfirmed: {counts['unknown']+counts['manual']}\nRetailer email cues (not verified): {sum(bool(r.get('native_restock_notice')) for r in results)}","inline":False},
        {"name":"🔎 What is blocking deals?","value":f"CompSniper: {comp_status}\nExact demand and profit gates remain active. Bundle costs must be verified.","inline":False},
        {"name":"➡️ Next step","value":"[Import reviewed sales](https://github.com/beauagoodwin/flipradar/blob/main/LOCAL_IMPORT.md) • [Bundle guide](https://github.com/beauagoodwin/flipradar/blob/main/BUNDLES.md)"+(f"\n[Full scan details]({run_url})" if run_url else ""),"inline":False}]
    return discord(title,desc,fields,color=0x4BA3FF)

def report_files(results,now,config,catalog,feed_status,leads,comp_rows=(),comp_status="not connected"):
    report={"checked_at":now.isoformat(),"products":results,"catalog_candidates":catalog,"qualified_research_leads":leads,"feeds":{"retail":feed_status[0],"sales":feed_status[1]}}
    (ROOT/"report.json").write_text(json.dumps(report,indent=2))
    lines=["# FlipRadar 4.0 scan",f"Checked: {now.isoformat()} (UTC)", "",
           f"**Retail feed:** {feed_status[0]} · **Sold feed:** {feed_status[1]}",
           "", "| Product / retailer | Stock signal | Retail | Net estimate | Notes |","|---|---|---:|---:|---|"]
    for r in results:
        # Remove table delimiter from externally supplied diagnostic strings.
        price=f"${r['price']:.2f}" if "price" in r else "—"
        e=r.get("economics",{})
        profit=f"${e['profit']:.2f}" if "profit" in e else "Unverified"
        reason=str(r["reason"]).replace("|","/")
        lines.append(f"| [{r['name']}]({r['url']}) · {r['retailer']} | {r['stock']} | {price} | {profit} | {reason} |")
    lines += ["","### Sales-backed price leads (stock not verified)"]
    for lead in leads:
        e=lead["economics"]; lines.append(f"- [{lead['name']}]({lead['url']}) — {lead['retailer']}, ${e['landed']:.2f} landed, ${e['profit']:.2f} estimated profit, {e['roi']*100:.0f}% ROI, {e['sales_count']} sales/60d; {e['recent_sales']} sales/14d.")
    if not leads: lines.append("- No qualifying sales-backed leads.")
    lines += ["","### Completed-sale evidence (direct links)"]
    for item in list(leads)+[r for r in results if r.get("economics",{}).get("profitable")]:
        lines.append(f"- {item['name']}: "+ " · ".join(f"[{x['sold_date']} ${x['gross_usd']:.2f}]({x['source_url']})" for x in item.get("sales",[])[:20]))
    lines += ["", "### CompSniper research (not buy alerts)", comp_status]
    groups={}
    for x in comp_rows:
        groups.setdefault((x["product_id"],x["quantity"]),[]).append(x)
    for (pid,q), group in sorted(groups.items(),key=lambda kv:(-len(kv[1]),kv[0])):
        recent=recent_count(group,config["limits"],now.date())
        prices=sorted(x["gross_usd"] for x in group)
        if q>1 or len(group)>=3:
            state="demand gate passed; verify retailer cost/stock" if demand_passes(group,config["limits"],now.date()) else "insufficient sample"
            lines.append(f"- {pid} ×{q}: {recent}/14d · {len(group)}/60d · lower-quartile revenue floor ${prices[(len(prices)-1)//4]:.2f} · {state}")
    lines += ["","### Manual retailer research links (not alerted)"]
    for r in config.get("manual_categories",[]): lines.append(f"- [{r['retailer']}]({r['url']}) — {r['note']}")
    lines += ["","### Newly discovered catalog links (unverified; not automatically added)"]
    for r in catalog[:20]: lines.append(f"- [{r['name'].replace('[','').replace(']','')}]({r['url']}) — {r['retailer']}")
    if not catalog: lines.append("- None available or discovery not yet successful.")
    lines.append("\nNo claim of guaranteed stock, resale value or profit. Only completed comparable-sale inputs qualify for profit alerts.")
    (ROOT/"report.md").write_text("\n".join(lines)+"\n")

def stock_signal(p,by_feed,sources,state,fetch,now,settings,force=False):
    pid=p["id"];scans=state.setdefault("scans",{})
    signals=[v for row in by_feed.get(pid,[]) if (v:=retail_row(row,p,now,settings)) is not None]
    if signals:
        key={(v["stock"],v.get("price"),v.get("inbound")) for v in signals}
        return max(signals,key=lambda v:v["checked_at"]) if len(key)==1 else {"stock":"unknown","reason":"Conflicting retail feed observations"}
    if p["access"]=="shopify":
        return shopify_signal(p,sources,state,now,settings) or {"stock":"unknown","reason":"No fresh authorized exact-variant feed observation"}
    if p["access"]=="page" and p.get("first_party_store") is True:
        old=scans.get(pid,{})
        if force or now.timestamp()-old.get("checked_at",0)>=p.get("interval_minutes",30)*60:
            signal={**fetch.check(p),"checked_at":now_utc().timestamp()}
            scans[pid]=signal
        else:
            signal=dict(old);signal["reason"]="Cached: "+signal.get("reason","Unknown")
        return signal
    return {"stock":"manual","reason":"Link only; approved feed required"}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--test-alert",action="store_true")
    ap.add_argument("--dry-run",action="store_true")
    ap.add_argument("--force-health",action="store_true")
    ap.add_argument("--force-scan",action="store_true")
    ap.add_argument("--restock-email",action="store_true",help="Accept retailer email metadata; no retailer or sales-network requests")
    args=ap.parse_args()
    if args.test_alert:
        if not discord("FlipRadar 3.0 is connected","Test message only. No real opportunity or purchase."): return 1
        print("Discord test delivered.");return 0
    config=json.loads((ROOT/"config.json").read_text()); settings=config["limits"]
    watch=json.loads((ROOT/"watchlist.json").read_text());products=[p for p in watch["products"] if brand_ok(p["name"])]
    with (ROOT/"sales.csv").open(newline="") as f: rows=list(csv.DictReader(f))
    path=ROOT/".flipradar"/"state.json"
    try: state=json.loads(path.read_text())
    except (OSError,ValueError): state={}
    if not isinstance(state,dict) or state.get("version")!=3: state={"version":3}
    scans=state.setdefault("scans",{});sent=state.setdefault("sent",{})
    now=now_utc(); local=now.astimezone(ZoneInfo("America/Chicago"));day=local.date().isoformat()
    from restock_notice import ingest, evaluate, fresh_notice, cached_rows
    if args.restock_email:
        try:
            accepted=ingest(os.environ.get("RESTOCK_NOTICES","[]"),watch,state,now,settings)
        except (ValueError,TypeError):
            print("Invalid restock notice payload",file=sys.stderr);return 1
        count, delivered, errors=evaluate(watch,state,cached_rows(ROOT,now.date()),now,settings,args.dry_run)
        print(f"Retailer email intake: {accepted} new notices; {count} fresh cues; {delivered} sales-backed check-only messages. No retailer or CompSniper requests.")
        if not args.dry_run:
            path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(state))
        return 1 if errors else 0
    fetch=Fetcher(state,now)
    retail,rs=read_feed("RETAIL");sales,ss=read_feed("SALES");rows+=sales_feed_rows(sales)
    # Public, reviewed sales cache is separate from 36-hour retail price observations.
    try:
        local_sales=json.loads((ROOT/"sku_sales.json").read_text(encoding="utf-8"))
        rows+=sales_feed_rows(local_sales.get("items",[]))
    except (OSError,ValueError,AttributeError):pass
    # CompSniper is fetched only by the separately quota-controlled daily workflow.
    from research_worker import merge_cache
    comp_rows=[]; comp_status="waiting for first successful sales refresh"
    try:
        data=json.loads((ROOT/"compsniper_sales.json").read_text(encoding="utf-8"))
        if data.get("schema_version")==1:
            comp_rows=merge_cache([],data["items"],now.date())
            rows+=sales_feed_rows(comp_rows,allow_floor=True)
            if data.get("checked_at"):
                comp_status=f"{len(comp_rows)} matched completed listings cached (rolling 60d)"
                if not comp_rows: comp_status="connected; no strict matches cached yet"
    except (OSError,ValueError,AttributeError,KeyError,TypeError): pass
    sources=watch.get("shopify_sources",[])
    drops=poll_shopify(sources,fetch,state,now)
    result=[]; lookup={p["id"]:p for p in products}; by_feed={}
    for row in retail:
        if isinstance(row,dict) and isinstance(row.get("listing_id"),str):
            by_feed.setdefault(row["listing_id"],[]).append(row)
    for p in products:
        pid=p["id"];base={k:p[k] for k in ("id","product_id","name","retailer","url")}
        comps=sales_details(p,rows,settings,now.date())
        # Availability is independent of CompSniper, sales history and API quota.
        signal=stock_signal(p,by_feed,sources,state,fetch,now,settings,args.force_scan)
        r={**base,**signal}
        r["native_restock_notice"]=fresh_notice(p,state,now,settings)
        if r["native_restock_notice"] and r["stock"]=="manual":
            r["reason"]="Retailer email reports restock; stock, seller, and checkout cost not verified"
        r["demand_verified"]=demand_passes(comps,settings,now.date())
        r["demand_60d"]=len(comps);r["demand_14d"]=recent_count(comps,settings,now.date())
        observation=r.get("checked_at",0)
        if r["stock"]=="in_stock" and now.timestamp()-observation>settings["stock_fresh_minutes"]*60:
            r.update(stock="unknown",reason="Stale availability observation")
            r.pop("price",None)
        if r["stock"]=="in_stock":
            r["sales"]=comps
            r["economics"]=economics({**p,"inbound":r.get("inbound",p["inbound"])},r["price"],[x["gross_usd"] for x in comps],settings,r["demand_14d"])
        hint={k:r[k] for k in ("stock","checked_at","price") if k in r}
        if r["stock"]=="in_stock":hint["estimated_landed"]=r["economics"]["landed"]
        state.setdefault("research_stock",{})[pid]=hint
        print(f"{p['retailer']} | {p['name']}: {r['stock']} — {r['reason']}; comps {r['demand_14d']}/14d, {r['demand_60d']}/60d")
        if r.get("diagnostic"): print("  observed product names:",json.dumps(r["diagnostic"],ensure_ascii=True)[:300])
        result.append(r)
    notice_count, notice_delivered, notice_errors=evaluate(watch,state,rows,now,settings,args.dry_run)
    print(f"Retailer email cues: {notice_count} fresh; {notice_delivered} sales-backed check-only messages")
    best=choose_best(result,settings)
    grouped={}
    for r in result:
        if r["stock"]!="manual": grouped.setdefault(r["product_id"],[]).append(r)
    # Do not reset dedupe on a fetch error; require confirmed unavailable
    # across monitored sources or a verified price that no longer qualifies.
    for pid,group in grouped.items():
        if all(r["stock"]=="unavailable" or (r["stock"]=="in_stock" and not notification_kind("in_stock",r.get("economics",{}),settings)) for r in group):
            sent.pop(pid,None)
    delivered=0; errors=notice_errors
    # Catalog discovery: public links only; never fetch a discovered page automatically.
    if args.force_scan or state.get("catalog_day")!=day:
        known={url_identity(p["url"]) for p in products}
        discovered=[]
        for source in config.get("discovery",[]):
            try:
                discovered.extend(fetch.discover(source,known))
            except Exception as e: print("Catalog unavailable:",source["retailer"],type(e).__name__)
        unique={x["url"]:x for x in discovered}
        state["catalog"]=list(unique.values())[:30];state["catalog_day"]=day
    catalog=state.get("catalog",[])+drops
    # Separate files preserve independent publishers; never overwrite one
    # source with another. Both use precisely the same demand and profit gate.
    documents=[]
    for filename in ("research.json","local_research.json"):
        try:
            doc=json.loads((ROOT/filename).read_text(encoding="utf-8"))
            for item in doc.get("items",[]):
                if isinstance(item,dict) and isinstance(item.get("sales"),list):
                    item["sales"] += [x for x in comp_rows if x["product_id"]==item.get("product_id") and x["quantity"]==1]
            documents.append(doc)
        except (OSError,ValueError,TypeError,AttributeError):pass
    leads=[r for r in merge_research_documents(documents,now,settings) if locked_matches(r,watch)]
    from bundle_monitor import bundle_leads
    try:
        bundle_data=json.loads((ROOT/"bundle_research.json").read_text(encoding="utf-8"))
        for item in bundle_data.get("items",[]):
            if not isinstance(item,dict) or not isinstance(item.get("sales"),list):continue
            p=lookup.get(item.get("listing_id"))
            if p:
                item["sales"] += [x for x in comp_rows if x["product_id"]==p["product_id"] and x["quantity"]==item.get("quantity")]
        leads.extend(bundle_leads(bundle_data,watch,now,settings))
    except (OSError,ValueError,TypeError):pass
    print(f"Sales-backed research candidates: {len(leads)} (10 sales/60d, 3/14d, cost and profit filters)")
    research_sent=state.setdefault("research_sent",{})
    ranked=[]
    last_alert=state.setdefault("last_alert",{})
    def ready(pid):
        prev=last_alert.get(pid.split("--bundle-")[0],0)
        return cooldown_ready(prev,now,settings)
    live_ids={r["product_id"] for r,_ in best}
    for r,kind in best:
        if ready(r["product_id"]) and needs_alert(sent.get(r["product_id"]),r,kind,settings):
            ranked.append((r,kind,lookup[r["id"]],sent))
    for r in leads:
        if not settings.get("alert_unverified_restock",False) or r["product_id"] in live_ids:continue
        if ready(r["product_id"]) and needs_alert(research_sent.get(r["product_id"]),r,"sales-lead",settings):
            ranked.append((r,"sales-lead",r,research_sent))
    ranked.sort(key=lambda x:(-x[0]["economics"]["profit"],-x[0]["economics"]["recent_sales"],-x[0]["economics"]["sales_count"],x[0]["economics"]["landed"]))
    selected=[]
    selected_skus=set()
    for candidate in ranked:
        sku=candidate[0]["product_id"].split("--bundle-")[0]
        if sku in selected_skus:continue
        selected_skus.add(sku);selected.append(candidate)
        if len(selected)>=settings["max_alerts_per_run"]:break
    for i,(r,kind,p,ledger) in enumerate(selected,1):
        if args.dry_run:continue
        if i>1:time.sleep(1)
        if notify(p,r,kind,i,len(selected)):
            ledger[r["product_id"]]={"kind":kind,"landed":r["economics"]["landed"],"listing_id":r["id"],"at":now.isoformat()}
            last_alert[r["product_id"].split("--bundle-")[0]]=now.timestamp()
            delivered+=1
        else:
            errors+=1
            break
    print(f"Opportunity alerts sent: {delivered} (live candidates: {len(best)}; price leads: {len(leads)})")
    # Send on initial deployment and once daily thereafter. Manual dispatch can
    # force a fresh status. The cache stores only public product observations.
    run_url=""
    if os.environ.get("GITHUB_REPOSITORY") and os.environ.get("GITHUB_RUN_ID"):
        run_url=f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    if (args.force_health or state.get("health_layout")!=7 or now.timestamp()-state.get("health_at",0)>=4*3600) and not args.dry_run:
        if health_report(result,config,(rs,ss),len(catalog),run_url,len([r for r in leads if r["product_id"] not in live_ids]) if settings.get("alert_unverified_restock",False) else 0,len(best),delivered,comp_status):
            state["health_day"]=day;state["health_at"]=now.timestamp();state["health_layout"]=7;print("Discord health report delivered.")
        else:errors+=1
    report_files(result,now,config,catalog,(rs,ss),leads,comp_rows,comp_status)
    if not args.dry_run:
        path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(state))
    return 1 if errors else 0

if __name__=="__main__": sys.exit(main())
