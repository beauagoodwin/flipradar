"""SKU filters and opt-in, explicitly permitted Shopify catalog watcher."""
import re
import json
from urllib.parse import urlsplit, urljoin

def brand_ok(title):
    s=str(title or "").lower()
    if not re.search(r"\b(?:schylling|nee[\s-]*doh)\b",s):return False
    return not re.search(r"\b(?:bulk|party\s*favors?|assorted\s+lots?|unbranded|lots?\s+of|multi[\s-]*pack|[2-9][0-9]*\s*[- ]?\s*(?:pack|count|ct|pcs))\b",s)

def seller_ok(row,p):
    expected=str(p.get("expected_seller","")).strip().casefold()
    if not expected:return False
    title=row.get("title")
    return (row.get("seller_verified") is True and row.get("seller_type")=="first_party"
            and str(row.get("seller_name","")).strip().casefold()==expected
            and str(row.get("retailer_item_id",""))==str(p.get("retailer_item_id",""))
            and row.get("single_unit") is True and brand_ok(title))

def catalog_source_ok(s):
    if not isinstance(s,dict) or s.get("enabled") is not True or s.get("permission_confirmed") is not True or s.get("first_party_verified") is not True:return False
    if not s.get("permission_ref") or s.get("currency")!="USD" or not s.get("retailer"):return False
    try:
        u=urlsplit(s.get("url",""))
        return u.scheme=="https" and bool(u.hostname) and not u.username and not u.password and u.port is None and u.path=="/products.json" and not u.query and not u.fragment
    except (ValueError,TypeError):return False

def parse_shopify(payload,source):
    """Accept only first-party authorized feed, exact product and variant IDs.
    Discovery entries are not alertable stock or sale data by themselves."""
    if not catalog_source_ok(source) or not isinstance(payload,dict) or not isinstance(payload.get("products"),list):return []
    from monitor import money
    out=[]
    for p in payload["products"][:250]:
        if not isinstance(p,dict):continue
        title=p.get("title","")
        vendor=str(p.get("vendor","")).casefold()
        if not brand_ok(title) or not ("schylling" in vendor or re.search(r"nee[\s-]*doh",vendor)):continue
        handle=str(p.get("handle",""));pid=str(p.get("id",""))
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",handle) or not pid.isdigit():continue
        variants=p.get("variants")
        if not isinstance(variants,list):continue
        for v in variants[:30]:
            if not isinstance(v,dict):continue
            vid=str(v.get("id",""))
            if not vid.isdigit() or v.get("available") not in (True,False) or type(v.get("available")) is not bool:continue
            price=money(v.get("price"))
            if price is None or price>10:continue
            variant=str(v.get("title","Default Title"))
            # Reject multi-packs or questionable variant labels.
            if not brand_ok(title+" "+variant):continue
            url=urljoin(source["url"],"/products/"+handle)+"?variant="+vid
            out.append({"name":(title+" — "+variant)[:100],"retailer":source["retailer"],"url":url,
                        "retailer_item_id":pid,"variant_id":vid,"sku":str(v.get("sku",""))[:80],
                        "price":price,"stock":"in_stock" if v["available"] else "unavailable"})
    return out[:250]

def poll_shopify(sources,fetch,state,now):
    """At most one fetch per approved host per 30 minutes; robots and blocks honored."""
    saved=state.setdefault("shopify_catalog",{})
    seen_hosts=set()
    for source in sources[:10]:
        if not catalog_source_ok(source):continue
        url=source["url"];host=urlsplit(url).hostname
        if host in seen_hosts:continue
        seen_hosts.add(host)
        prior=saved.get(url,{})
        if now.timestamp()-prior.get("checked_at",0)<30*60:continue
        try:
            if not fetch.permitted(url):continue
            values=parse_shopify(json.loads(fetch.get(url)),source)
            before={x["variant_id"] for x in prior.get("items",[])}
            # First baseline is inventory, not a false new drop.
            drops=[x for x in values if prior and x["variant_id"] not in before]
            saved[url]={"checked_at":now.timestamp(),"items":values,"drops":drops}
        except Exception as e:
            print("Approved catalog unavailable:",source["retailer"],type(e).__name__)
    return [{**x,"note":"New authorized catalog variant; separate sales validation required"} for entry in saved.values() if now.timestamp()-entry.get("checked_at",0)<30*60 for x in entry.get("drops",[])][:30]

def shopify_signal(p,sources,state,now,settings):
    if p.get("access")!="shopify" or not p.get("variant_id"):return None
    for source in sources:
        if not catalog_source_ok(source) or source["retailer"]!=p.get("retailer"):continue
        prior=state.get("shopify_catalog",{}).get(source["url"],{})
        at=prior.get("checked_at",0)
        if now.timestamp()-at>settings["stock_fresh_minutes"]*60:continue
        for item in prior.get("items",[]):
            if (item["retailer_item_id"]==str(p["retailer_item_id"]) and item["variant_id"]==str(p["variant_id"])
                and item["url"]==p["url"] and brand_ok(item["name"])):
                return {"stock":item["stock"],"price":item["price"],"checked_at":at,
                        "reason":"Approved first-party Shopify exact variant; verify checkout"}
    return None

def locked_matches(item,watch):
    """Require exact locked retailer/item identity, ignoring only tracking query params."""
    from urllib.parse import parse_qs
    def key(url):
        try:
            u=urlsplit(url)
            if u.scheme!="https" or not u.hostname or u.username or u.password:return None
            bits=parse_qs(u.query)
            return (u.hostname,u.path.rstrip("/"),tuple((k,tuple(bits.get(k,[]))) for k in ("ID","variant")))
        except (ValueError,TypeError):return None
    k=key(item.get("url",""))
    return bool(k and any(p["product_id"]==item.get("product_id") and p["retailer"]==item.get("retailer")
                          and key(p["url"])==k for p in watch.get("products",[])))

def cooldown_ready(last_epoch,now,settings):
    """A clock-based minimum between any two alerts for an exact model/SKU."""
    if not isinstance(last_epoch,(int,float)) or isinstance(last_epoch,bool):return False
    return now.timestamp()-last_epoch>=settings["alert_cooldown_hours"]*3600
