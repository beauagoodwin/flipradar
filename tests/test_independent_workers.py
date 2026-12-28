import datetime as dt
import unittest
import json
from pathlib import Path
from unittest.mock import Mock
from comps_archive import empty_archive, add_response, archive_rows, group_members, group_metrics, refresh_days, prune_archive
from compsniper_worker import MODELS, reserve, sale_row, reclassify
from monitor import stock_signal, economics, notification_kind, sales_feed_rows, sales_details, merchant_identity, parse_page
from research_worker import merge_cache
from test_compsniper_worker import item, CANDY, REGULAR, TODAY
D=dt.timedelta
ROOT=Path(__file__).resolve().parent.parent
S=json.loads((ROOT/"config.json").read_text())["limits"]
WATCH=json.loads((ROOT/"watchlist.json").read_text())
def state(history=None):
    return {"schema_version":1,"reservations":[],"history":history or {},"smoke_done":True}
def watch(*pids):
    return {"products":[{"product_id":p,"name":p} for p in pids]}
class WorkerIndependence(unittest.TestCase):
    def test_verified_store_alias_and_out_of_stock_heading(self):
        self.assertEqual(merchant_identity("Toys & Co."),merchant_identity("Toys and Co."))
        self.assertNotEqual(merchant_identity("Toys & Co."),merchant_identity("Third Party"))
        p=next(x for x in WATCH["products"] if x["id"]=="needoh-nice-cube-toys-and-co")
        html="<h1>Nice Cube NeeDoh</h1><p>Out of stock, in store and online.</p>"
        self.assertEqual(parse_page(html,p)["stock"],"unavailable")
    def test_stock_without_any_sales_or_api(self):
        now=dt.datetime.now(dt.timezone.utc)
        p=next(x for x in WATCH["products"] if x["access"]=="page")
        fetch=Mock();fetch.check.return_value={"stock":"in_stock","price":2.0,"reason":"test product"}
        saved={}
        sig=stock_signal(p,{},[],saved,fetch,now,S)
        self.assertEqual(sig["stock"],"in_stock")
        fetch.check.assert_called_once_with(p)
        econ=economics(p,sig["price"],[],S,0)
        self.assertIsNone(notification_kind(sig["stock"],econ,S))
        stock_signal(p,{},[],saved,fetch,now,S)
        self.assertEqual(fetch.check.call_count,1)
    def test_live_alert_still_requires_profit_and_actual_demand(self):
        s=economics({"inbound":0,"outbound":6,"max_price":10},4,[40]*10,S,3)
        self.assertEqual(notification_kind("in_stock",s,S),"qualified")
        self.assertIsNone(notification_kind("unknown",s,S))
        self.assertIsNone(notification_kind("in_stock",economics({"inbound":0,"outbound":6,"max_price":10},4,[40]*9,S,3),S))
    def test_groups_share_one_search_without_mixing_variants(self):
        w=watch(REGULAR,"needoh-nice-cube-blue","needoh-nice-cube-purple")
        tasks=reserve(state(),w,TODAY,"1-1")
        self.assertEqual(len(tasks),1)
        self.assertEqual(tasks[0]["query"],"NeeDoh Nice Cube")
        self.assertEqual(len(tasks[0]["members"]),3)
        archive=empty_archive()
        add_response(archive,REGULAR,{"items":[item(title="NeeDoh Nice Cube Blue New",itemId="123456789012"),
           item(title="NeeDoh Nice Cube Purple New",itemId="123456789013",url="https://www.ebay.com/itm/123456789013")]},TODAY)
        rows=archive_rows(archive,group_members(w,MODELS),TODAY,sale_row)
        self.assertEqual({x["product_id"] for x in rows},{"needoh-nice-cube-blue","needoh-nice-cube-purple"})
    def test_refresh_cooldown_and_incremental(self):
        w=watch(CANDY,REGULAR);st=state({CANDY:TODAY.isoformat()})
        first=reserve(st,w,TODAY+D(days=1),"1-1")
        self.assertEqual([t["product_id"] for t in first],[REGULAR])
        self.assertEqual(reserve(state({CANDY:TODAY.isoformat()}),watch(CANDY),TODAY+D(days=30),"1-1"),[])
        archive=empty_archive()
        add_response(archive,CANDY,{"items":[item()]},TODAY)
        tick=TODAY+D(days=45)
        task=reserve(state({CANDY:TODAY.isoformat()}),watch(CANDY),tick,"1-1",archive=archive)[0]
        self.assertEqual(task["sold_after"],(TODAY-D(days=3)).isoformat())
    def test_strong_refresh_after_two_weeks(self):
        a=empty_archive();rows=[]
        for i in range(10):
            sid=str(123456789000+i)
            rows.append(item(itemId=sid,url="https://www.ebay.com/itm/"+sid))
        add_response(a,CANDY,{"items":rows},TODAY)
        st=state({CANDY:TODAY.isoformat()})
        self.assertFalse(reserve(st,watch(CANDY),TODAY+D(days=13),"1-1",archive=a))
        self.assertEqual(len(reserve(st,watch(CANDY),TODAY+D(days=14),"2-1",archive=a)),1)
        self.assertEqual(refresh_days([{"sales_60d":3,"sales_14d":0}]),30)
    def test_archive_keeps_rejections_and_reprocesses_without_network(self):
        a=empty_archive();w=watch(CANDY)
        add_response(a,CANDY,{"items":[item(bestOfferAccepted=True,acceptedOfferPriceStatus="pending"),
            item(itemId="123456789013",url="https://www.ebay.com/itm/123456789013",title="NeeDoh Nice Cube Candy Swirl choose color")]},TODAY)
        self.assertEqual(len(a["groups"][CANDY]),2)
        self.assertFalse(reclassify({"items":[]},a,w,TODAY))
        add_response(a,CANDY,{"items":[item(bestOfferAccepted=True,acceptedOfferPriceStatus="found",acceptedOfferPriceCurrency="USD",acceptedOfferPrice="15")]},TODAY)
        self.assertEqual(len(reclassify({"items":[]},a,w,TODAY)),1)
        self.assertFalse(reclassify({"items":[]},a,w,TODAY+D(days=61)))
        self.assertEqual(len(a["groups"][CANDY]),2)
        prune_archive(a,TODAY+D(days=181));self.assertFalse(a["groups"][CANDY])
    def test_price_floor_and_duplicate_sale_id(self):
        floor=sale_row(CANDY,item(shippingType="paid",shippingPrice="9"),TODAY)
        full={**floor,"gross_includes_shipping":True,"gross_usd":32,"price_basis":"gross"}
        self.assertFalse(sales_feed_rows([floor]))
        self.assertEqual(sales_feed_rows([floor],allow_floor=True),[floor])
        self.assertEqual(merge_cache([floor],[full],TODAY)[0]["gross_usd"],32)
        self.assertEqual(len(sales_details({"id":CANDY},[floor,full],S,TODAY)),1)
        self.assertEqual(sales_details({"id":CANDY},[floor,full],S,TODAY)[0]["gross_usd"],32)
