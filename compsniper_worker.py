"""Quota-capped sold-comps research using the authorized CompSniper API.

A compact public transaction archive retains both matched and rejected sale facts.
No credentials, account data or full raw API responses are logged or saved. The retailer monitor never calls this API.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from research_worker import merge_cache
from comps_archive import (GROUP_QUERIES, group_members, as_day, empty_archive, ensure_archive,
                           prune_archive, add_response, archive_rows, archived_ids, group_metrics, classify_group,
                           refresh_days, stock_priority)

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "compsniper_state.json"
SALES = ROOT / "compsniper_sales.json"
ARCHIVE = ROOT / "compsniper_archive.json"
BASE = "https://api.compsniper.com"
DAILY = 3
ROLLING = 90
# Explicit model vocabulary. Unknown models require a reviewed rule, not fuzzy matching.
MODELS = {
    "needoh-nice-cube-candy-swirl": ("nice cube", "candy swirl|candy cane swirl"),
    "needoh-nice-cube-glitter-glow-assorted": ("nice cube", "glitter", "glow"),
    "needoh-nice-cube-wow-flake": ("nice cube", "wow flake|wow snowflake|wow snow flake"),
    "needoh-nice-cube-glow": ("nice cube", "glow"),
    "needoh-ginger-glowman": ("ginger glowman",),
    "needoh-polar-penguin": ("polar glow penguin",),
    "needoh-nice-cube-swirl": ("nice cube", "swirl"),
    "needoh-nice-cube-blue": ("nice cube", "blue"),
    "needoh-nice-cube-purple": ("nice cube", "purple"),
    "needoh-nice-cube": ("nice cube",),
    "needoh-nice-berg": ("nice berg|niceberg",),
    "needoh-dream-drop-pink": ("dream drop|dreamdrop", "pink"),
    "needoh-dream-drop": ("dream drop|dreamdrop",),
    "needoh-gumdrop": ("gumdrop|gum drop",),
    "needoh-nice-ice-baby": ("nice ice baby",),
    "needoh-color-change-cube": ("color chang(?:e|ing)|colour chang(?:e|ing)", "cube"),
    "needoh-color-change": ("color chang(?:e|ing)|colour chang(?:e|ing)",),
    "needoh-teenie-fuzz": ("teenie", "fuzz ball"),
    "needoh-super-fuzz": ("super", "fuzz ball"),
    "needoh-fuzz-ball-assorted": ("fuzz ball",),
    "needoh-groovy-glob": ("groovy glob",),
    "needoh-hot-shot-teenie": ("hot shot", "teenie"),
    "needoh-cool-cats": ("cool cats",),
    "needoh-cloud-pleaser": ("cloud pleaser",),
    "needoh-worlds-smallest": ("world s smallest|worlds smallest",),
}
QUERIES = {
    "needoh-nice-cube-candy-swirl": "NeeDoh candy swirl",
    "needoh-nice-cube-glitter-glow-assorted": "NeeDoh glitter glow",
    "needoh-nice-cube-wow-flake": "NeeDoh wow flake",
    "needoh-nice-cube-glow": "NeeDoh nice cube glow",
    "needoh-nice-ice-baby": "NeeDoh nice ice baby",
    "needoh-fuzz-ball-assorted": "NeeDoh fuzz ball",
}
GENERIC = set(("schylling needoh nee doh authentic original genuine new brand nib bnib sealed "
               "unopened factory retail packaging package box in nip stress relief sensory fidget toy "
               "toys squishy squeeze squish squishable super soft solid viral tiktok hot rare htf "
               "hard to find trending christmas holiday seasonal limited edition collectible "
               "an a the for kids adult adults adhd autism anxiety and of by with free shipping "
               "random assorted color colors colour colours may vary single one pc piece "
               "pack pcs pieces count set bundle lot x").split())
BAD = re.compile(r"\b(?:choose|choice|pick|select|selection|bulk|party favor|unbranded|fake|"
                 r"replica|dupe|inspired|used|damaged|defect|empty|opened|loose|miniature|"
                 r"mixed|variety|different|assortment of|accessor(?:y|ies)|replacement|"
                 r"keychain|key chain|case|display|preorder|pre order|you get|or)\b")
Q_RE = re.compile(r"\b(?:lot of|set of|bundle of|pack of|quantity)\s+([0-9]+)\b|"
                  r"\b([0-9]+)\s*(?:pack|pk|pcs?|pieces?|count|ct|x)\b|\bx\s*([0-9]+)\b")
COLORS = {"pink", "white", "blue", "purple", "green", "orange", "yellow", "red", "black", "clear", "rainbow"}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
OPENER = build_opener(NoRedirect())
class APIError(Exception):
    pass

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)

def uint(value):
    if isinstance(value, bool):
        return None
    try:
        n = int(value)
        return n if n >= 0 and str(n) == str(value) else None
    except (TypeError, ValueError):
        return None

def request(path, key, params=None):
    url = BASE + path + ("?" + urlencode(params) if params else "")
    req = Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                "User-Agent": "FlipRadar/4.1"})
    for attempt in range(2):
        try:
            with OPENER.open(req, timeout=75) as res:
                body = json.loads(res.read(8_000_001))
                if not isinstance(body, dict):
                    raise APIError("Unexpected response shape")
                return body, res.headers
        except HTTPError as e:
            try:
                body = json.loads(e.read(65536))
                code = body.get("code") if isinstance(body, dict) else None
            except (ValueError, OSError):
                body, code = {}, None
            if attempt == 0 and ((e.code == 429 and code == "rate_limited") or
                                 (e.code == 503 and code != "quota_exceeded")):
                try:
                    wait = float(e.headers.get("Retry-After") or body.get("retry_after") or 2)
                except (ValueError, TypeError):
                    wait = 2
                if math.isfinite(wait) and 0 <= wait <= 60:
                    time.sleep(wait + .5)
                    continue
            safe = {"quota_exceeded", "rate_limited", "unauthorized", "invalid_params",
                    "server_busy", "upstream_unavailable", "upstream_blocked"}
            raise APIError(f"HTTP {e.code}: {code if isinstance(code,str) and code in safe else 'request failed'}") from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise APIError("Network or response error; not retried") from None
    raise APIError("Retry limit reached")

def allowance(data, headers):
    # The account endpoint is a non-search usage read. Refuse paid plan/unknown quota;
    # stop with ten free requests reserved for other account use. Never buy credits.
    plan = headers.get("X-Plan", data.get("plan"))
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    quota = uint(headers.get("X-Usage-Limit", data.get("quota", usage.get("quota", usage.get("limit")))))
    remaining = uint(headers.get("X-Usage-Remaining", data.get("remaining", usage.get("remaining"))))
    if isinstance(plan, dict):
        plan = plan.get("name") or plan.get("id")
    if str(plan).lower() not in ("basic", "free") or quota != 100 or remaining is None or remaining > 100:
        raise APIError("Cannot confirm free Basic plan and remaining allowance; stopped safely")
    return max(0, remaining - 10)

def normalize(title):
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()

def classify(pid, title):
    """Fail closed for extra model/variant/quantity words. No guessing from images."""
    if pid not in MODELS or not isinstance(title, str) or len(title) > 350:
        return None
    # A plus sign can indicate an extra product; reject (not needed for same-SKU bundles).
    if "+" in title or "/" in title:
        return None
    title = re.sub(r"100\s*%", "", title)
    t = normalize(title)
    t = re.sub(r"\bstress ball\b", "stress relief", t)
    if not re.search(r"\b(?:nee\s?doh|schylling)\b", t) or BAD.search(t):
        return None
    q_matches = list(Q_RE.finditer(t))
    counts = {int(next(v for v in m.groups() if v)) for m in q_matches}
    if len(counts) > 1:
        return None
    q = next(iter(counts), 1)
    if not 1 <= q <= 6:
        return None
    if pid == "needoh-fuzz-ball-assorted" and re.search(r"\b(?:super|teenie)\b", t):
        return None
    remainder = Q_RE.sub(" ", t)
    if not q_matches and re.search(r"\b(?:pack|pk|lot|bundle|set|pcs|pieces|count|ct)\b", remainder):
        return None
    if q > 1 and (pid in {"needoh-nice-ice-baby","needoh-hot-shot-teenie","needoh-teenie-fuzz","needoh-worlds-smallest"} or not re.search(r"\b(?:sealed|unopened)\b", t)):
        return None
    for pattern in MODELS[pid]:
        match = re.search(r"\b(?:" + pattern + r")\b", remainder)
        if not match:
            return None
        remainder = remainder[:match.start()] + " " + remainder[match.end():]
    # Candy swirl has an intrinsic pink/white colorway. Other color-specific sales
    # must match a locked color; random-color sales are matched at assortment level.
    allowed = GENERIC | ({"pink", "white"} if pid.endswith("candy-swirl") else set())
    if set(remainder.split()) - allowed:
        return None
    return q

def price(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and 0 < v < 1000 and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None

def sale_row(pid, item, today):
    if not isinstance(item, dict) or item.get("listingType") != "sold":
        return None
    q = classify(pid, item.get("title"))
    if q is None or item.get("soldCurrency") != "USD":
        return None
    if (item.get("conditionId") is not None and str(item["conditionId"]) != "1000") or (item.get("conditionId") is None and str(item.get("condition","")).lower() != "new"):
        return None
    # Item price is actual and can safely bound gross even if shipping paid is unknown.
    # Ignore shipping revenue, and keep deducting full outbound postage in economics.
    if item.get("shippingType") == "pickup":
        return None
    ship = item.get("shippingPrice")
    exact_gross = item.get("shippingType") == "free" and ship is None
    if item.get("shippingType") == "free" and ship is not None:
        try: exact_gross = not isinstance(ship,bool) and float(ship)==0
        except (TypeError,ValueError): exact_gross=False
    if item.get("bestOfferAccepted") is True:
        if item.get("acceptedOfferPriceStatus") != "found" or item.get("acceptedOfferPriceCurrency") != "USD":
            return None
        gross = price(item.get("acceptedOfferPrice"))
    elif item.get("bestOfferAccepted") is False:
        gross = price(item.get("soldPrice"))
    else:
        return None
    sid = str(item.get("itemId", ""))
    from monitor import ebay_item_id
    if not re.fullmatch(r"[0-9]{9,15}", sid) or ebay_item_id(item.get("url")) != sid or gross is None:
        return None
    try:
        day = dt.date.fromisoformat(item["endedAt"][:10])
    except (ValueError, TypeError, KeyError):
        return None
    if not 0 <= (today-day).days < 60:
        return None
    return {"product_id": pid, "sale_id": sid, "sold_date": day.isoformat(),
            "gross_usd": round(gross, 2), "source_url": "https://www.ebay.com/itm/" + sid,
            "condition":"new","quantity":q,"completed":True,"verified":True,
            "exact_match":True,"gross_includes_shipping":exact_gross,"currency":"USD",
            "price_basis":"gross" if exact_gross else "item_only_lower_bound","source":"compsniper",
            "sealed": q > 1}

def reclassify(cache, archive, watch, today):
    """A learned classifier can reuse saved evidence without paying for a search."""
    groups=group_members(watch,MODELS)
    known_ids=archived_ids(archive)
    legacy=[x for x in cache.get("items",[]) if x.get("sale_id") not in known_ids]
    return merge_cache(legacy,archive_rows(archive,groups,today,sale_row),today)

def reserve(state, watch, today, run, smoke=False, archive=None, cache=None, hints=None):
    stamp = today.isoformat()
    if state.get("schema_version") != 1 or not isinstance(state.get("reservations"), list) or not isinstance(state.get("history"), dict):
        raise APIError("Quota ledger missing or invalid; no searches")
    archive=archive if archive is not None else empty_archive()
    cache=cache if cache is not None else {"items":[]}
    hints=hints or {}
    entries=[]
    for r in state["reservations"]:
        d=dt.date.fromisoformat(r["date"])
        if d>today or not isinstance(r["product_id"],str):
            raise APIError("Invalid quota history")
        if (today-d).days < 31:entries.append(r)
    state["reservations"]=entries
    remaining=max(0,min(DAILY - sum(r["date"]==stamp for r in entries),ROLLING-len(entries)))
    if remaining == 0 or any(r.get("run")==run for r in entries):return []
    if smoke and not state.get("smoke_done"):
        tasks=[{"product_id":"__smoke__","query":"nintendo switch oled"}]
    else:
        tasks=[]
        known={p["product_id"]:p for p in watch["products"] if p["product_id"] in MODELS}
        groups=group_members(watch,MODELS)
        priority={pid:i for i,pid in enumerate(MODELS)}
        queued=[]
        for gid,members in groups.items():
            last=as_day(state["history"].get(gid))
            if last is not None and last>today:raise APIError("Invalid research history date")
            # Failed/reserved-only searches may retry after three days; avoid a daily loop.
            if any(r["product_id"]==gid and (today-dt.date.fromisoformat(r["date"])).days<3 for r in entries):continue
            metrics=[]
            if last is not None:
                # Evaluate demand at the previous snapshot, not today's depleted recent window.
                metrics=group_metrics(merge_cache([x for x in cache.get("items",[]) if x.get("product_id") in members and x.get("sale_id") not in archive["groups"].get(gid,{})],classify_group(archive["groups"].get(gid,{}),members,last,sale_row),last),members,last)
                if (today-last).days<refresh_days(metrics):continue
            fallback=known.get(gid,known[members[0]])
            query=GROUP_QUERIES.get(gid,QUERIES.get(gid,re.sub(r"\s*\(.*\)|\s+Fidget Toys?$|\s+Toy$","",fallback["name"],flags=re.I)))
            # An established archive permits incremental searches with a three-day overlap.
            # Legacy searches without a saved result archive require a fresh 60-day baseline.
            since=today-dt.timedelta(days=59)
            if last is not None and gid in archive["groups"]:
                since=max(since,last-dt.timedelta(days=3))
            score=(last is not None, gid not in hints, refresh_days(metrics), hints.get(gid,1000),
                   last or dt.date.min,min(priority[p] for p in members))
            queued.append((score,{"product_id":gid,"query":query,"members":members,"sold_after":since.isoformat()}))
        tasks=[t for _,t in sorted(queued,key=lambda x:x[0])[:remaining]]
    for t in tasks:entries.append({**t,"date":stamp,"run":run})
    return tasks

def search(key, task, today):
    # Raw exact-section results retain lots for local quantity filtering. Smoke uses provider's standard cleanup.
    smoke=task["product_id"]=="__smoke__"
    params={"keyword":task["query"],"ebaySite":"ebay.com","sold":"true","count":240,
            "sortOrder":"endedRecently","relevance":"true" if smoke else "false"}
    if not smoke:
        params.update(exactMatch="true",itemCondition="new",bestOfferPrice="true",
                      soldAfter=task.get("sold_after",(today-dt.timedelta(days=59)).isoformat()))
    return request("/v1/scrape", key, params)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("phase",choices=("reserve","fetch"))
    ap.add_argument("--smoke",action="store_true")
    args=ap.parse_args()
    today=dt.datetime.now(dt.timezone.utc).date()
    run=os.environ.get("GITHUB_RUN_ID","")+"-"+os.environ.get("GITHUB_RUN_ATTEMPT","")
    if not re.fullmatch(r"[0-9]+-[0-9]+",run):raise APIError("Run only in the quota-controlled GitHub workflow")
    state=read_json(STATE)
    watch=read_json(ROOT/"watchlist.json")
    archive=ensure_archive(read_json(ARCHIVE))
    cache=read_json(SALES)
    if args.phase=="reserve":
        try: stock=read_json(ROOT/".flipradar"/"state.json")
        except (OSError,ValueError):stock={}
        tasks=reserve(state,watch,today,run,args.smoke,archive,cache,stock_priority(watch,stock,dt.datetime.now(dt.timezone.utc)))
        if tasks:write_json(STATE,state)
        print(f"Reserved {len(tasks)} search slot(s); recent product groups are skipped")
        return
    tasks=[r for r in state["reservations"] if r.get("run")==run and r.get("date")==today.isoformat()]
    if len(tasks)>DAILY:raise APIError("Quota reservation invalid; stopped")
    prune_archive(archive,today)
    rows=reclassify(cache,archive,watch,today)
    def persist(force=False):
        nonlocal cache
        if force or rows!=cache.get("items"):
            cache={"schema_version":1,"checked_at":dt.datetime.now(dt.timezone.utc).isoformat(),"items":rows}
            write_json(SALES,cache)
        if archive!=read_json(ARCHIVE):write_json(ARCHIVE,archive)
    persist()
    if not tasks:
        print(f"No research due; reused {len(rows)} matched sales locally without API access.")
        return
    key=os.environ.get("COMPSNIPER_API_KEY","").strip()
    if not key:raise APIError("GitHub secret COMPSNIPER_API_KEY not configured")
    data,headers=request("/v1/account/usage",key)
    limit=allowance(data,headers)
    if limit==0:
        print("Free allowance reserve reached; cached data remains available")
        return
    groups=group_members(watch,MODELS)
    for task in tasks[:limit]:
        pid=task["product_id"]
        data,headers=search(key,task,today)
        if not isinstance(data.get("items"),list):raise APIError("Missing item results")
        if pid=="__smoke__":
            summary=data.get("summary") or {}; median=price(summary.get("median")); count=uint(summary.get("count"))
            if median is None or count is None:raise APIError("Smoke search returned no usable median/sample")
            print(f"Nintendo Switch OLED median: ${median:.2f}; sample size: {count}")
            state["smoke_done"]=True
        else:
            saved=add_response(archive,pid,data,today)
            rows=reclassify(cache,archive,watch,today)
            state["history"][pid]=today.isoformat()
            metrics=group_metrics(rows,groups[pid],today)
            state.setdefault("observations",{})[pid]={"date":today.isoformat(),"returned":len(data["items"]),
                "archived":len(archive["groups"][pid]),"matches":metrics,"refresh_days":refresh_days(metrics),
                "may_be_truncated":bool(data.get("hasNextPage"))}
            print(f"{pid}: {len(data['items'])} returned; {saved} reusable listing facts; refresh after {refresh_days(metrics)} days")
        persist(force=True)
        write_json(STATE,state)
        remaining=uint(headers.get("X-Usage-Remaining"))
        if remaining is None or remaining<=10:break
    print(f"Rolling cache: {len(rows)} distinct matched sale listings; archive: {len(archived_ids(archive))} public listing IDs.")
    for gid,members in groups.items():
        for sample in group_metrics(rows,members,today):
            print(f"{sample['product_id']} x{sample['quantity']}: {sample['sales_14d']} sold/14d; {sample['sales_60d']} sold/60d")

if __name__=="__main__":
    try:
        main()
    except (APIError,OSError,ValueError,KeyError,TypeError) as e:
        print(str(e) if isinstance(e,APIError) else "Invalid local state or response; stopped safely")
        raise SystemExit(1)
