"""Zero-cost research queue. No network requests, no credentials, no paid AI."""
import json
from pathlib import Path
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parent
def queue(watch):
    groups={}
    for p in watch["products"]:
        groups.setdefault(p["product_id"],p)
    priority=("candy-swirl","glitter","wow-flake","ginger","penguin")
    def rank(p):
        return next((i for i,x in enumerate(priority) if x in p["product_id"]),len(priority))
    return [{"product_id":p["product_id"],"query":p["name"]+(f" sealed {q} pack" if q>1 else " new single"),"quantity":q,"retailer_url":p["url"]} for p in sorted(groups.values(),key=rank) for q in (4,6,3,5,2,1)]
if __name__=="__main__":
    print(json.dumps({"checked_at":datetime.now(timezone.utc).isoformat(),"items":queue(json.loads((ROOT/"watchlist.json").read_text()))},indent=2))
