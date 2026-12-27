#!/usr/bin/env python3
"""Local, human-reviewed completed-sale intake. No eBay requests or credentials."""
import argparse
import csv
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qs
from sku_monitor import brand_ok, locked_matches

from monitor import (ROOT, direct_retail_url, ebay_item_id, money, nonnegative,
                     timestamp, economics, research_items, sales_details, recent_count,
                     demand_passes)

INPUT=ROOT/".local-input"
OUT=ROOT/"local_research.json"
CACHE=ROOT/"sku_sales.json"
COLUMNS=["product_id","name","retailer","url","retail_price","inbound","outbound",
         "observed_at","seller_verified","seller_name","seller_type","evidence","fulfillment_evidence","public_share_allowed"]
SALE_COLUMNS=["product_id","source_url","sold_date","gross_usd","condition","quantity",
              "completed","exact_match","actual_total_verified","public_share_allowed"]
ORIGINS={"https://github.com/beauagoodwin/flipradar","https://github.com/beauagoodwin/flipradar.git",
         "git@github.com:beauagoodwin/flipradar.git","ssh://git@github.com/beauagoodwin/flipradar.git"}

def yes(value): return str(value).strip().lower()=="true"

def read_table(path,columns):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        sample=f.read(4096);f.seek(0)
        try: dialect=csv.Sniffer().sniff(sample,delimiters=",\t")
        except csv.Error: dialect=csv.excel
        reader=csv.DictReader(f,dialect=dialect)
        if not reader.fieldnames or not set(columns).issubset(reader.fieldnames):
            raise ValueError("Missing required CSV/TSV column(s): "+", ".join(sorted(set(columns)-set(reader.fieldnames or []))))
        return [{k:str(r.get(k) or "").strip() for k in columns} for r in reader]

def init():
    INPUT.mkdir(exist_ok=True)
    for name,cols in (("candidates.csv",COLUMNS),("completed.csv",SALE_COLUMNS)):
        path=INPUT/name
        if not path.exists():
            with path.open("w",encoding="utf-8",newline="") as f: csv.writer(f).writerow(cols)
        print(path.relative_to(ROOT))
    print("Open these in Excel or Sheets. Review eBay Product Research in your own browser: https://www.ebay.com/sh/research")
    print("Only record data you are authorized to share. No cookies, private seller/buyer data, or login details.")

def valid_candidate(r,now,settings):
    pid=r.get("product_id","")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,120}",pid): return None,"invalid exact product ID"
    if not direct_retail_url(r.get("url")): return None,"not a recognized direct product URL"
    if not brand_ok(r.get("name")):return None,"not an eligible single-unit branded NeeDoh"
    if not all(r.get(k) for k in ("name","retailer","evidence","fulfillment_evidence")):
        return None,"missing item / cost evidence"
    if r.get("seller_type")!="first_party" or r.get("seller_name","").casefold()!=r.get("retailer","").casefold():return None,"not the first-party retailer"
    if not yes(r.get("seller_verified")) or not yes(r.get("public_share_allowed")):
        return None,"seller or sharing permission not attested"
    observed=timestamp(r.get("observed_at"))
    # An actual price observation must be recent, not just a new file date.
    if observed is None or not (-60<=now.timestamp()-observed<=24*3600):
        return None,"price observation missing, older than 24h, or future-dated"
    retail=money(r.get("retail_price")); inbound=nonnegative(r.get("inbound")); outbound=nonnegative(r.get("outbound"))
    if retail is None or inbound is None or outbound is None: return None,"missing / invalid single-unit costs"
    p={"id":pid,"product_id":pid,"inbound":inbound,
       "outbound":max(outbound,settings["min_outbound_shipping"]),"max_price":settings["max_unit_cost"]}
    e=economics(p,retail,[],settings)
    if not e["eligible"]: return None,"landed cost exceeds cap"
    # Strip tracking query fields from URLs before publishing. Keep known public product/variant IDs only.
    u=urlsplit(r["url"]);q=parse_qs(u.query)
    allowed={k:v[0] for k,v in q.items() if k in ("ID","variant") and len(v)==1 and v[0].isdigit()}
    clean_url=urlunsplit((u.scheme,u.netloc,u.path,urlencode(allowed),""))
    # Only reviewed data fields; omit any private/raw input columns.
    item={"product_id":pid,"name":r["name"][:100],"retailer":r["retailer"][:50],"url":clean_url,
          "retail_price":retail,"inbound":inbound,"outbound":p["outbound"],"currency":"USD",
          "seller_verified":True,"seller_type":"first_party","seller_name":r["retailer"],"evidence":r["evidence"][:240],"fulfillment_evidence":r["fulfillment_evidence"][:240],
          "observed_at":r["observed_at"]}
    return (item,e),None

def normalize_sale(r):
    if not all(yes(r.get(k)) for k in ("completed","exact_match","actual_total_verified","public_share_allowed")): return None
    sid=ebay_item_id(r.get("source_url"))
    price=money(r.get("gross_usd"))
    if not sid or price is None or r.get("condition","").lower()!="new" or str(r.get("quantity"))!="1":return None
    try: date=dt.date.fromisoformat(r.get("sold_date","")).isoformat()
    except (ValueError,TypeError): return None
    return {"product_id":r["product_id"],"sale_id":sid,"sold_date":date,"gross_usd":price,
            "source_url":"https://www.ebay.com/itm/"+sid,"verified":True,
            "exact_match":True,"condition":"new","quantity":1,"completed":True,
            "currency":"USD","gross_includes_shipping":True}

def build(candidates,sales,now,settings):
    """Return a schema-3 bundle, diagnostics and cost-screened shortlist.
    The shared monitor's validator is applied again to all accepted rows."""
    valid_sales=[v for r in sales if (v:=normalize_sale(r)) is not None]
    acceptable=[];rejected=[];shortlist=[]
    for row_no,r in enumerate(candidates,2):
        val,reason=valid_candidate(r,now,settings)
        if reason: rejected.append((row_no,reason));continue
        item,base=val
        shortlist.append((item,base))
        # Independently dedupe and reject conflicting records before inclusion.
        matches=sales_details({"id":item["product_id"]},valid_sales,settings,now.date())
        nrecent=recent_count(matches,settings,now.date())
        if not demand_passes(matches,settings,now.date()):
            rejected.append((row_no,f"only {len(matches)}/{settings['min_sales']} sales in 60d; {nrecent}/{settings['min_recent_sales']} in 14d"));continue
        item["sales"]=[{**s,"product_id":item["product_id"],"verified":True,"exact_match":True,
                        "condition":"new","quantity":1,"completed":True,"currency":"USD",
                        "gross_includes_shipping":True} for s in matches[:100]]
        # Use precisely the same cost and profit validation as GitHub.
        probe={"schema_version":3,"checked_at":now.isoformat(),"items":[item]}
        check=research_items(probe,now,settings)
        if not check: rejected.append((row_no,"profit/ROI below threshold after costs"));continue
        acceptable.append((item,check[0]))
    acceptable.sort(key=lambda x:(-x[1]["economics"]["profit"],-x[1]["economics"]["recent_sales"],-x[1]["economics"]["sales_count"],x[1]["economics"]["landed"]))
    selected=[];seen=set()
    for item,lead in acceptable:
        if item["product_id"] in seen:continue
        seen.add(item["product_id"]);selected.append(item)
        if len(selected)>=settings["max_alerts_per_run"]:break
    return {"schema_version":3,"checked_at":now.isoformat(),"items":selected},rejected,sorted(shortlist,key=lambda x:(x[1]["required_comp"],x[1]["landed"]))

def build_sku_cache(sales,now,settings,watch,prior=None):
    """Cache only explicitly public-shareable, user-verified completed rows.
    Retain rolling 60-day exact model/SKU evidence, never cookie/session data."""
    allowed={r["product_id"] for r in watch["products"]}
    rows=[v for r in sales if (v:=normalize_sale(r)) is not None]
    if isinstance(prior,dict) and isinstance(prior.get("items"),list):
        from monitor import sales_feed_rows
        rows+=sales_feed_rows(prior["items"])
    out=[]
    for pid in sorted(allowed):
        comps=sales_details({"id":pid},rows,settings,now.date())
        for r in comps[:250]:
            out.append({**r,"product_id":pid,"verified":True,"exact_match":True,"condition":"new","quantity":1,
                        "completed":True,"currency":"USD","gross_includes_shipping":True})
    return {"items":out}

def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True,stderr=subprocess.DEVNULL).strip()

def publish_check():
    # Never handle, read or transmit credentials. Use existing Git authentication.
    if git("rev-parse","--show-toplevel").replace("\\","/").rstrip("/")!=str(ROOT).replace("\\","/").rstrip("/"):
        raise ValueError("Run in the FlipRadar Git clone.")
    if git("branch","--show-current")!="main":raise ValueError("Switch to main before publishing.")
    if git("remote","get-url","origin") not in ORIGINS or git("remote","get-url","--push","origin") not in ORIGINS:
        raise ValueError("Origin is not the expected FlipRadar repository.")
    if git("status","--porcelain"):raise ValueError("Commit or remove unrelated changes before publishing (keep inputs in .local-input/).")
    subprocess.run(["git","fetch","origin","main"],cwd=ROOT,check=True)
    if git("rev-parse","HEAD")!=git("rev-parse","origin/main"):
        raise ValueError("Local main is not up to date; git pull --ff-only, then rerun.")

def write_bundle(bundle,path=OUT):
    old=None
    try:old=json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):pass
    # Don't push the same item/cost/sales set just because a clock ticked.
    if old and old==bundle:return False
    if old and path==OUT and old.get("items")==bundle["items"]:
        checked=timestamp(old.get("checked_at"))
        if checked is not None and dt.datetime.now(dt.timezone.utc).timestamp()-checked<24*3600:return False
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(bundle,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    tmp.replace(path);return True

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode",choices=["init","shortlist","review","write","publish"])
    ap.add_argument("--candidates",type=Path,default=INPUT/"candidates.csv")
    ap.add_argument("--sales",type=Path,default=INPUT/"completed.csv")
    ap.add_argument("--confirm-public",action="store_true",help="Attest selected records and evidence may be shared in a public GitHub repo.")
    a=ap.parse_args()
    if a.mode=="init":init();return 0
    try:
        cfg=json.loads((ROOT/"config.json").read_text(encoding="utf-8"));settings=cfg["limits"]
        now=dt.datetime.now(dt.timezone.utc)
        watch=json.loads((ROOT/"watchlist.json").read_text(encoding="utf-8"))
        candidates=read_table(a.candidates,COLUMNS)
        unknown=sum(not locked_matches(r,watch) for r in candidates)
        if unknown:print(f"Skipping {unknown} unlocked listings; add exact IDs to watchlist.json only after review.")
        candidates=[r for r in candidates if locked_matches(r,watch)]
        sales=[] if a.mode=="shortlist" else read_table(a.sales,SALE_COLUMNS)
        bundle,rejected,shortlist=build(candidates,sales,now,settings)
        if a.mode=="shortlist":
            for item,e in shortlist:
                print(f"{item['name']} | ${e['landed']:.2f} landed | needs conservative gross comp >= ${e['required_comp']:.2f}\n  {item['url']}")
                query=urlencode({"_nkw":item["name"],"LH_Complete":1,"LH_Sold":1})
                print("  Manually review: https://www.ebay.com/sch/i.html?"+query)
            print(f"{len(shortlist)} affordable candidates. Search links above are manual review only, never Discord opportunities.")
            return 0
        for n,why in rejected:print(f"Candidate row {n}: SKIP — {why}")
        leads=research_items(bundle,now,settings)
        for index,r in enumerate(leads,1):
            e=r["economics"];print(f"{index}. {r['name']}: ${e['profit']:.2f} estimated net / {e['roi']*100:.0f}% ROI / ${e['landed']:.2f} landed / {e['sales_count']} sold 60d / {e['recent_sales']} sold 14d\n   {r['url']}")
        print(f"{len(leads)} qualified — live retail stock not confirmed.")
        watch=json.loads((ROOT/"watchlist.json").read_text(encoding="utf-8"))
        try:prior=json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError,ValueError):prior={}
        cache=build_sku_cache(sales,now,settings,watch,prior)
        print(f"{len(cache['items'])} distinct, reviewed sales retained for exact watchlist IDs.")
        if a.mode=="review":return 0
        if not a.confirm_public:raise ValueError("Public repo: use --confirm-public only for data explicitly permitted to be shared; never private screenshots or session data.")
        if a.mode=="publish":publish_check()
        changed=write_bundle(cache,CACHE)
        if leads:changed=write_bundle(bundle) or changed
        if not changed:print("No file change.");return 0
        print("Wrote reviewed public-shareable SKU cache and any qualifying price leads.")
        if a.mode=="publish":
            subprocess.run(["git","add","--","local_research.json","sku_sales.json"],cwd=ROOT,check=True)
            subprocess.run(["git","commit","-m","Import reviewed completed-sale opportunities"],cwd=ROOT,check=True)
            subprocess.run(["git","push","origin","main"],cwd=ROOT,check=True)
            print("Pushed; GitHub Actions will revalidate and notify Discord. Delivery not yet verified.")
        return 0
    except (OSError,ValueError,subprocess.CalledProcessError) as e:
        print("Import stopped:",str(e) if isinstance(e,ValueError) else type(e).__name__,file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
