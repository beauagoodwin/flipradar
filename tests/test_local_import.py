import unittest
import datetime as dt
import json
from pathlib import Path
from unittest.mock import patch
from local_import import build, build_sku_cache
from sku_monitor import brand_ok, seller_ok, parse_shopify, catalog_source_ok, shopify_signal, cooldown_ready, locked_matches
from monitor import research_items, merge_research_documents, notify, health_report
ROOT=Path(__file__).parent.parent
S=json.loads((ROOT/"config.json").read_text())["limits"]
WATCH=json.loads((ROOT/"watchlist.json").read_text())
NOW=dt.datetime(2026,12,27,18,tzinfo=dt.timezone.utc)
PID="needoh-nice-cube-blue"
def candidate(**kwargs):
    return {"product_id":PID,"name":"NeeDoh Nice Cube Blue","retailer":"Walmart",
            "url":"https://www.walmart.com/ip/1107995384","retail_price":"5","inbound":"0","outbound":"6",
            "observed_at":NOW.isoformat(),"seller_verified":"true","seller_name":"Walmart","seller_type":"first_party",
            "evidence":"TEST ONLY","fulfillment_evidence":"TEST ONLY","public_share_allowed":"true",**kwargs}
def sales(n=10):
    return [{"product_id":PID,"source_url":"https://www.ebay.com/itm/"+str(123456789300+i),
             "sold_date":(NOW.date()-dt.timedelta(days=(i+1 if i<3 else 20+i))).isoformat(),
             "gross_usd":"40","condition":"new","quantity":"1","completed":"true","exact_match":"true",
             "actual_total_verified":"true","public_share_allowed":"true"} for i in range(n)]
class IntakeTests(unittest.TestCase):
    def test_complete(self):
        bundle,skips,short=build([candidate()],sales(),NOW,S)
        self.assertEqual(len(bundle["items"]),1)
        self.assertEqual(len(short),1)
        self.assertEqual(len(skips),0)
        self.assertEqual(len(research_items(bundle,NOW,S)),1)
    def test_short_volume_and_price(self):
        self.assertFalse(build([candidate()],sales(9),NOW,S)[0]["items"])
        self.assertFalse(build([candidate(inbound="8")],sales(),NOW,S)[0]["items"])
        self.assertFalse(build([candidate(seller_name="Marketplace seller")],sales(),NOW,S)[0]["items"])
        self.assertFalse(build([candidate(name="Unbranded bulk toy")],sales(),NOW,S)[0]["items"])
    def test_missing_verification(self):
        rows=sales();rows[0]["actual_total_verified"]="false"
        self.assertFalse(build([candidate()],rows,NOW,S)[0]["items"])
        self.assertFalse(build([candidate(public_share_allowed="false")],sales(),NOW,S)[0]["items"])
    def test_stale_price(self):
        self.assertFalse(build([candidate(observed_at="2026-12-01T00:00:00Z")],sales(),NOW,S)[0]["items"])
    def test_cache(self):
        cache=build_sku_cache(sales(),NOW,S,WATCH)
        self.assertEqual(len(cache["items"]),10)
        self.assertEqual(len(build_sku_cache(sales(),NOW,S,WATCH,cache)["items"]),10)
        self.assertEqual(len(build_sku_cache([],NOW+dt.timedelta(days=61),S,WATCH,cache)["items"]),0)
    def test_merge_and_discord(self):
        bundle,_,_=build([candidate()],sales(),NOW,S)
        leads=merge_research_documents([bundle,bundle],NOW,S)
        self.assertEqual(len(leads),1)
        with patch("monitor.discord",return_value=True) as call:
            notify(leads[0],leads[0],"sales-lead")
            self.assertIn("Walmart — $5.00",call.call_args.args[2][0]["value"])
            self.assertIn("ROI",call.call_args.args[1])
            self.assertIn("Average sold",call.call_args.args[2][1]["value"])
            self.assertEqual(call.call_args.args[2][3]["value"].count("https://www.ebay.com/itm/"),4)
        with patch("monitor.discord",return_value=True) as call:
            health_report([{"stock":"no_demand_data","retailer":"Walmart"}],{},("not configured","not configured"),0,"")
            self.assertIn("0 qualifying opportunities",call.call_args.args[1])
            self.assertIn("Sales evidence missing: **1**",call.call_args.args[2][0]["value"])
    def test_no_filler_and_brand(self):
        self.assertTrue(brand_ok("Schylling NeeDoh Nice Cube"))
        self.assertTrue(brand_ok("Nee Doh Nice Cube Assorted Colors"))
        for name in ("NeeDoh party favors","NeeDoh 4-pack","NeeDoh bulk","Unbranded NeeDoh","Squish random"):
            self.assertFalse(brand_ok(name),name)
class ShopifyTests(unittest.TestCase):
    source={"retailer":"Test Fixture Shop","url":"https://example.com/products.json","enabled":True,
            "permission_confirmed":True,"first_party_verified":True,"permission_ref":"TEST ONLY","currency":"USD"}
    payload={"products":[{"id":112,"handle":"nee-doh-nice-cube","title":"Schylling NeeDoh Nice Cube","vendor":"Schylling",
                           "variants":[{"id":789,"title":"Blue","price":"5.99","available":True,"sku":"CUBE-BLUE"}]}]}
    def test_opt_in_and_variant(self):
        values=parse_shopify(self.payload,self.source)
        self.assertEqual(len(values),1)
        self.assertEqual(values[0]["variant_id"],"789")
        self.assertEqual(values[0]["url"],"https://example.com/products/nee-doh-nice-cube?variant=789")
        self.assertFalse(parse_shopify(self.payload,{**self.source,"permission_confirmed":False}))
        self.assertFalse(catalog_source_ok({**self.source,"url":"https://example.com/search"}))
    def test_seller_lock(self):
        p=next(x for x in WATCH["products"] if x["retailer"]=="Target")
        row={"seller_verified":True,"seller_type":"first_party","seller_name":"Target",
             "retailer_item_id":p["retailer_item_id"],"single_unit":True,"title":p["name"]}
        self.assertTrue(seller_ok(row,p))
        self.assertFalse(seller_ok({**row,"seller_name":"Third party"},p))
        self.assertFalse(seller_ok({**row,"retailer_item_id":"0"},p))
    def test_cooldown_and_exact_lock(self):
        self.assertTrue(cooldown_ready(NOW.timestamp()-8*3600,NOW,S))
        self.assertFalse(cooldown_ready(NOW.timestamp()-7*3600,NOW,S))
        self.assertTrue(locked_matches(candidate(),WATCH))
        self.assertFalse(locked_matches(candidate(url="https://www.walmart.com/ip/3459071077"),WATCH))
    def test_no_malformed_price_or_availability(self):
        bad={"products":[{**self.payload["products"][0],"variants":[{"id":789,"title":"Blue","price":"5","available":"true"}]}]}
        self.assertFalse(parse_shopify(bad,self.source))
if __name__=="__main__": unittest.main()
