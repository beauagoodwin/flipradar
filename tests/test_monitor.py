import json
import unittest
import datetime as dt
from pathlib import Path
from monitor import parse_page, economics, sales_for, notification_kind

S=json.loads((Path(__file__).parent.parent/"config.json").read_text())["limits"]
P={"id":"cube","name":"Nice Cube","url":"https://example.com/cube","search":"Nice Cube","inbound":2,"outbound":6,"max_price":10}

def html(availability="InStock", price="5.99", currency="USD", title="Nice Cube", extra=""):
    ld={"@context":"https://schema.org","@type":"Product","name":title,"offers":{"@type":"Offer","availability":"https://schema.org/"+availability,"price":price,"priceCurrency":currency}}
    return '<script type="application/ld+json">'+json.dumps(ld)+'</script>'+extra

class TestMonitor(unittest.TestCase):
    def test_exact_stock(self): self.assertEqual(parse_page(html(),P)["price"],5.99)
    def test_out_of_stock(self): self.assertEqual(parse_page(html("OutOfStock"),P)["stock"],"unavailable")
    def test_pause_overrides_schema(self): self.assertEqual(parse_page(html(extra="<p>We're taking a short pause on new orders.</p>"),P)["stock"],"unavailable")
    def test_other_product(self): self.assertEqual(parse_page(html(title="Other Cube"),P)["stock"],"unknown")
    def test_wrong_currency(self): self.assertEqual(parse_page(html(currency="CAD"),P)["stock"],"unknown")
    def test_comps_missing(self):
        e=economics(P,5.99,[],S)
        self.assertNotIn("profit",e)
        self.assertIsNone(notification_kind("in_stock",e,S))
    def test_profit_filters(self):
        e=economics(P,5.99,[35,36,38,40,45]*2,S,recent_sales=3)
        self.assertTrue(e["profitable"])
        self.assertEqual(notification_kind("in_stock",e,S),"qualified")
        self.assertFalse(economics(P,5.99,[15]*10,S,recent_sales=3)["profitable"])
    def test_limit(self):
        self.assertFalse(economics(P,27,[100]*5,S)["eligible"])
    def test_sales_dedupe_and_stale(self):
        today=dt.date(2026,12,24)
        base={"product_id":"cube","sale_id":"123456789012","sold_date":"2026-12-22","gross_usd":"35","source_url":"https://www.ebay.com/itm/123456789012"}
        rows=[base,base,{**base,"sale_id":"123456789013","sold_date":"2026-10-01","source_url":"https://www.ebay.com/itm/123456789013"},{**base,"sale_id":"3","source_url":"https://example.com"}]
        self.assertEqual(sales_for(P,rows,S,today),[35])

from monitor import (choose_best, needs_alert, retail_row, research_items, Fetcher,
                     sales_feed_rows, url_identity, timestamp, ProductParser)

class V2Tests(unittest.TestCase):
    def test_url_identity_matches_correct_product(self):
        ld={"@type":"Product","name":"NeeDoh Nice Cube | Official Shop",
            "url":P["url"],"offers":{"@type":"Offer","price":"5.99","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        self.assertEqual(parse_page('<script type="application/ld+json">'+json.dumps(ld)+'</script>',P)["stock"],"in_stock")
    def test_alias(self):
        self.assertEqual(parse_page(html(title="Cube Nice"),{**P,"aliases":["Cube Nice"]})["stock"],"in_stock")
    def test_paused_and_blocked(self):
        self.assertEqual(parse_page(html(extra="<p>Verify you are human</p>"),P)["stock"],"unknown")
        self.assertTrue(parse_page(html(extra="<p>Verify you are human</p>"),P)["blocked"])
    def test_ambiguous_offers(self):
        ld={"@type":"Product","name":"Nice Cube","offers":[{"@type":"Offer","price":"5.99","priceCurrency":"USD","availability":"InStock"},
              {"@type":"Offer","price":"9.99","priceCurrency":"USD","availability":"InStock"}]}
        self.assertEqual(parse_page('<script type="application/ld+json">'+json.dumps(ld)+'</script>',P)["stock"],"unknown")
    def test_cross_retailer_cheapest_and_dedup(self):
        p={**P,"product_id":"cube"}
        a={**p,"stock":"in_stock","economics":economics(p,5,[40]*10,S,recent_sales=3)}
        b={**p,"id":"other","stock":"in_stock","economics":economics(p,6,[40]*10,S,recent_sales=3)}
        self.assertEqual(choose_best([b,a],S)[0][0]["id"],"cube")
        self.assertFalse(needs_alert({"kind":"qualified","landed":a["economics"]["landed"]},a,"qualified",S))
        self.assertTrue(needs_alert({"kind":"research","landed":a["economics"]["landed"]},a,"qualified",S))
    def test_feed_safety(self):
        now=dt.datetime(2026,12,25,tzinfo=dt.timezone.utc)
        row={"listing_id":"cube","product_id":"cube","url":P["url"],"currency":"USD",
             "observed_at":now.isoformat(),"seller_verified":True,"ships_to_us":True,"stock":"in_stock","price":5.99}
        self.assertEqual(retail_row(row,P,now,S)["price"],5.99)
        self.assertIsNone(retail_row({**row,"seller_verified":False},P,now,S))
        self.assertIsNone(retail_row({**row,"observed_at":"2026-12-24T12:00:00Z"},P,now,S))
        self.assertIsNone(retail_row({**row,"product_id":"different"},P,now,S))
    def test_sales_feed_no_asking_prices(self):
        row={"verified":True,"condition":"new","quantity":1,"completed":True,"currency":"USD","gross_includes_shipping":True}
        self.assertEqual(sales_feed_rows([row,{**row,"completed":False}]),[row])
    def test_research_expiration(self):
        now=dt.datetime(2026,12,25,tzinfo=dt.timezone.utc)
        self.assertEqual(research_items({"schema_version":3,"checked_at":"2026-12-20T00:00:00Z","items":[]},now,S),[])
        item={"name":"Cube","retailer":"Store","evidence":"Indexed only","url":"https://example.com/product"}
        self.assertEqual(research_items({"checked_at":now.isoformat(),"items":[item]},now,S),[])
    def test_blocked_host_cooldown(self):
        now=dt.datetime(2026,12,25,tzinfo=dt.timezone.utc);state={}
        f=Fetcher(state,now);f.backoff("example.com",3600)
        self.assertFalse(Fetcher(state,now).ready("example.com"))
        self.assertTrue(Fetcher(state,now+dt.timedelta(hours=2)).ready("example.com"))

from monitor import direct_retail_url, sales_details, recent_count, demand_passes, ebay_item_id

class DemandFirstTests(unittest.TestCase):
    now=dt.datetime(2026,12,27,18,tzinfo=dt.timezone.utc)
    def sales(self, count=10, recent=3, gross=38):
        rows=[]
        for i in range(count):
            sid=str(123456789100+i)
            date=self.now.date()-dt.timedelta(days=2+i if i<recent else 20+i)
            rows.append({"product_id":"cube-blue","sale_id":sid,"sold_date":date.isoformat(),
                         "gross_usd":gross,"source_url":"https://www.ebay.com/itm/"+sid,
                         "verified":True,"exact_match":True,"completed":True,
                         "condition":"new","quantity":1,"currency":"USD","gross_includes_shipping":True})
        return rows
    def item(self, rows=None, **changes):
        return {"product_id":"cube-blue","name":"NeeDoh Nice Cube Blue","retailer":"Five Below",
                "url":"https://www.fivebelow.com/products/needoh-nice-cube-blue",
                "retail_price":5,"inbound":0,"outbound":6,"currency":"USD","seller_verified":True,"seller_type":"first_party","seller_name":"Five Below",
                "evidence":"TEST FIXTURE ONLY: listed price","fulfillment_evidence":"TEST FIXTURE ONLY: fee-free local pickup",
                "sales":self.sales() if rows is None else rows,**changes}
    def get(self,*rows):
        return research_items({"schema_version":3,"checked_at":self.now.isoformat(),"items":list(rows)},self.now,S)
    def test_direct_url(self):
        for url in ("https://www.target.com/c/fidget-toys-games/rms-usa/-/N-9",
                    "https://www.fivebelow.com/search?q=needoh","https://www.macys.com/shop/toys",
                    "https://www.walmart.com/search?q=needoh","https://www.barnesandnoble.com/",
                    "https://www.ebay.com/sch/i.html?_nkw=toy","https://fake.example/products/cube"):
            self.assertFalse(direct_retail_url(url),url)
        for url in ("https://www.target.com/p/-/A-1012454167","https://www.macys.com/shop/product/toy?ID=27015086",
                    "https://www.walmart.com/ip/20661206199","https://www.barnesandnoble.com/w/abc/1147123123",
                    "https://www.fivebelow.com/products/abc-123"):
            self.assertTrue(direct_retail_url(url),url)
    def test_min_ten_and_recent(self):
        self.assertEqual(len(self.get(self.item())),1)
        self.assertEqual(self.get(self.item(self.sales(9))),[])
        self.assertEqual(self.get(self.item(self.sales(10,2))),[])
        self.assertEqual(self.get(self.item(self.sales(10,0))),[])
    def test_never_accept_unsold_or_unverified(self):
        for field,value in (("completed",False),("exact_match",False),("verified",False),("quantity",2),("gross_includes_shipping",False)):
            rows=self.sales();rows[0][field]=value
            self.assertEqual(self.get(self.item(rows)),[],field)
    def test_duplicate_id_and_source_mismatch(self):
        rows=self.sales(9); rows.append(dict(rows[0]))
        self.assertEqual(self.get(self.item(rows)),[])
        rows=self.sales();rows[0]["source_url"]=rows[1]["source_url"]
        self.assertEqual(self.get(self.item(rows)),[])
        rows=self.sales();rows.append({**rows[0],"gross_usd":999})
        self.assertEqual(self.get(self.item(rows)),[])
    def test_cost_profit_and_unknown_shipping(self):
        self.assertEqual(self.get(self.item(inbound=7)),[])
        self.assertEqual(self.get(self.item(inbound=None)),[])
        self.assertEqual(self.get(self.item(self.sales(gross=12))),[])
        self.assertEqual(self.get(self.item(url="https://www.target.com/c/toys")),[])
    def test_sorted_dedup_and_proof(self):
        a=self.item();b=self.item(retail_price=4,url="https://www.target.com/p/-/A-12345",retailer="Target",seller_name="Target")
        lead=self.get(a,b)[0]
        self.assertEqual(lead["retailer"],"Target")
        self.assertEqual(lead["economics"]["sales_count"],10)
        self.assertEqual(lead["economics"]["recent_sales"],3)
        self.assertEqual(lead["stock"],"unknown")
        self.assertEqual(len(lead["sales"]),10)
    def test_60_day_window(self):
        rows=self.sales()
        rows[0]["sold_date"]=(self.now.date()-dt.timedelta(days=59)).isoformat()
        self.assertEqual(len(sales_details({"id":"cube-blue"},rows,S,self.now.date())),10)
        rows[0]["sold_date"]=(self.now.date()-dt.timedelta(days=60)).isoformat()
        self.assertEqual(len(sales_details({"id":"cube-blue"},rows,S,self.now.date())),9)
    def test_asking_price_not_accepted(self):
        self.assertIsNone(ebay_item_id("https://www.ebay.com/sch/i.html?_nkw=toy"))
        self.assertIsNone(ebay_item_id("https://fake.example/itm/123456789012"))
        self.assertEqual(ebay_item_id("https://www.ebay.com/itm/slug/123456789012"),"123456789012")

if __name__=="__main__": unittest.main()
