"""Source-independent research planning and reviewed sale cache. No network or paid calls."""
import json
from pathlib import Path
from datetime import datetime, timezone, date
from urllib.parse import urlencode
from monitor import ebay_item_id, money, valid_comp_price
ROOT=Path(__file__).resolve().parent
PRIORITY=("candy-swirl","glitter","wow-flake","ginger","penguin")
def merge_cache(old, incoming, today):
    valid={}; conflicts=set()
    for x in list(old)+list(incoming):
        if not isinstance(x,dict):continue
        try:
            sid=ebay_item_id(x["source_url"]); q=x["quantity"]
            if not sid or sid!=str(x["sale_id"]) or type(q)!=int or not 1<=q<=6:continue
            if not 0<=(today-date.fromisoformat(x["sold_date"])).days<60:continue
            if not all(x.get(k) is True for k in ("verified","exact_match","completed")) or not valid_comp_price(x,allow_floor=True):continue
            if q>1 and x.get("sealed") is not True:continue
            if x.get("condition")!="new" or x.get("currency")!="USD" or not money(x["gross_usd"]):continue
            if not isinstance(x["product_id"],str) or not x["product_id"]:continue
            row={k:x[k] for k in ("product_id","quantity","sold_date","gross_usd","condition","currency","verified","exact_match","completed","gross_includes_shipping")}
            row.update(sale_id=sid,source_url="https://www.ebay.com/itm/"+sid,sealed=x.get("sealed") is True,gross_usd=float(x["gross_usd"]))
            if x.get("gross_includes_shipping") is False:
                row.update(price_basis="item_only_lower_bound",source="compsniper")
            if sid in valid and valid[sid]!=row:
                old=valid[sid]
                same=all(old[k]==row[k] for k in ("product_id","quantity","sold_date","sale_id","sealed"))
                if same and old["gross_includes_shipping"]!=row["gross_includes_shipping"]:
                    full, floor=(old,row) if old["gross_includes_shipping"] else (row,old)
                    if full["gross_usd"]>=floor["gross_usd"]:valid[sid]=full
                    else:conflicts.add(sid)
                else:conflicts.add(sid)
            else:valid[sid]=row
        except (KeyError,TypeError,ValueError):continue
    return [valid[k] for k in sorted(valid) if k not in conflicts]
def queue(watch, cache=(), history=None, today=None):
    today=today or datetime.now(timezone.utc).date()
    history=history or {}
    groups={}
    for p in watch["products"]:groups.setdefault(p["product_id"],p)
    def rank(p):
        pid=p["product_id"]
        last=history.get(pid,"0001-01-01")
        priority=next((i for i,x in enumerate(PRIORITY) if x in pid),len(PRIORITY))
        recent=sum(x["product_id"]==pid and (today-date.fromisoformat(x["sold_date"])).days<14 for x in cache)
        return (last,priority,-recent,pid)
    return [{"product_id":p["product_id"],"query":p["name"],"classify_quantities":[1,2,3,4,5,6],"retailer_url":p["url"],"public_search":"https://www.ebay.com/sch/i.html?"+urlencode({"_nkw":p["name"],"LH_Sold":1,"LH_Complete":1})} for p in sorted(groups.values(),key=rank)]
def plan(watch, cache, history, today, used_month=0, used_today=0):
    tasks=queue(watch,cache,history,today)
    remaining=max(0,min(3-used_today,90-used_month))
    eligible=[x for x in tasks if history.get(x["product_id"])!=today.isoformat()]
    return {"public_research":tasks,"optional_api_queries":eligible[:remaining],"api_budget_remaining":max(0,90-used_month)}
if __name__=="__main__":
    today=datetime.now(timezone.utc).date()
    watch=json.loads((ROOT/"watchlist.json").read_text())
    print(json.dumps(plan(watch,[],{},today),indent=2))
