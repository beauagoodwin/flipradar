"""Local/public transaction evidence cache. Never contains API credentials or account details."""
import datetime as dt
from collections import defaultdict
from monitor import ebay_item_id

KEEP_DAYS = 180
GROUP_ALIASES = {
    "needoh-nice-cube-blue": "needoh-nice-cube",
    "needoh-nice-cube-purple": "needoh-nice-cube",
    "needoh-dream-drop-pink": "needoh-dream-drop",
}
GROUP_QUERIES = {"needoh-nice-cube":"NeeDoh Nice Cube", "needoh-dream-drop":"NeeDoh Dream Drop"}
FIELDS = ("itemId","url","title","condition","conditionId","listingType","shippingPrice",
          "shippingCurrency","shippingType","soldPrice","soldCurrency","bestOfferAccepted",
          "acceptedOfferPrice","acceptedOfferPriceCurrency","acceptedOfferPriceStatus","endedAt")
def group_id(pid):
    return GROUP_ALIASES.get(pid,pid)
def group_members(watch, known):
    groups={}
    for p in watch["products"]:
        pid=p["product_id"]
        if pid in known:
            groups.setdefault(group_id(pid),set()).add(pid)
    return {k:sorted(v) for k,v in groups.items()}
def as_day(value):
    try:return dt.date.fromisoformat(str(value)[:10])
    except (ValueError,TypeError):return None
def empty_archive():
    return {"schema_version":1,"groups":{}}
def ensure_archive(doc):
    if not isinstance(doc,dict) or doc.get("schema_version")!=1 or not isinstance(doc.get("groups"),dict):
        raise ValueError("invalid comp archive")
    return doc
def prune_archive(doc,today):
    for group in doc["groups"].values():
        for sid,row in list(group.items()):
            day=as_day(row.get("endedAt")) or as_day(row.get("_seen"))
            if day is None or not 0 <= (today-day).days < KEEP_DAYS:
                group.pop(sid,None)
    return doc
def add_response(doc, gid, data, today):
    """Save usable public listing facts, including rows not currently accepted by the filters."""
    group=doc["groups"].setdefault(gid,{})
    saved=0
    for item in data["items"]:
        if not isinstance(item,dict):continue
        sid=ebay_item_id(item.get("url"))
        if not sid or str(item.get("itemId"))!=sid:continue
        row={}
        for k in FIELDS:
            v=item.get(k)
            if v is None or isinstance(v,(bool,int,float)):
                row[k]=v
            elif isinstance(v,str):
                row[k]=v[:500]
        row["itemId"]=sid
        row["url"]="https://www.ebay.com/itm/"+sid
        row["_seen"]=today.isoformat()
        row["_similar"]=data.get("matchQuality")=="similar"
        old=group.get(sid,{})
        # Prefer an exact-search observation over a similar-result fallback;
        # retain an already resolved offer price when a later search is pending.
        if old and not old.get("_similar") and row["_similar"]:continue
        if (old.get("acceptedOfferPriceStatus")=="found" and
            row.get("acceptedOfferPriceStatus")!="found" and
            row.get("bestOfferAccepted") is True and old.get("endedAt")==row.get("endedAt")):
            for k in ("acceptedOfferPrice","acceptedOfferPriceCurrency","acceptedOfferPriceStatus"):
                row[k]=old.get(k)
        group[sid]=row; saved+=1
    prune_archive(doc,today)
    return saved
def classify_group(group, members, today, matcher):
    result=[]
    for row in group.values():
        if row.get("_similar"):continue
        matches=[v for pid in members if (v:=matcher(pid,row,today)) is not None]
        if len(matches)==1:result.append(matches[0])
    return result
def archive_rows(doc, groups, today, matcher):
    rows=[]
    for gid, members in groups.items():
        rows.extend(classify_group(doc["groups"].get(gid,{}),members,today,matcher))
    return rows
def archived_ids(doc):
    return {sid for group in doc["groups"].values() for sid in group}
def group_metrics(rows,members,asof):
    buckets=defaultdict(dict)
    for row in rows:
        if row.get("product_id") not in members:continue
        day=as_day(row.get("sold_date"))
        if day is None or not 0<=(asof-day).days<60:continue
        buckets[(row["product_id"],row["quantity"])][row["sale_id"]]=row
    samples=[]
    for (pid,q),by_id in buckets.items():
        values=list(by_id.values())
        n=len(values); recent=sum((asof-as_day(x["sold_date"])).days<14 for x in values)
        prices=sorted(x["gross_usd"] for x in values)
        samples.append({"product_id":pid,"quantity":q,"sales_60d":n,"sales_14d":recent,
                        "median":round((prices[(n-1)//2]+prices[n//2])/2,2)})
    return sorted(samples,key=lambda x:(-x["sales_60d"],-x["sales_14d"],x["product_id"],x["quantity"]))
def refresh_days(metrics):
    if any(x["sales_60d"]>=10 and x["sales_14d"]>=3 for x in metrics):return 14
    if any(x["sales_60d"]>=3 for x in metrics):return 30
    return 45

def stock_priority(watch,state,now):
    """Stock is an optional ranking hint, NEVER a prerequisite for research."""
    hints={}
    if not isinstance(state,dict):return hints
    for p in watch["products"]:
        r=state.get("research_stock",{}).get(p["id"],{})
        if not isinstance(r,dict) or r.get("stock")!="in_stock":continue
        try:
            age=now.timestamp()-float(r["checked_at"])
            landed=float(r["estimated_landed"])
            if not 0<=age<=3*3600 or not 0<landed<=10:continue
            gid=group_id(p["product_id"])
            hints[gid]=min(landed,hints.get(gid,landed))
        except (KeyError,TypeError,ValueError):pass
    return hints
