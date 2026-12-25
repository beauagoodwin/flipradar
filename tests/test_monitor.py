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
        self.assertEqual(notification_kind("in_stock",e,S),"research")
    def test_profit_filters(self):
        e=economics(P,5.99,[35,36,38,40,45],S)
        self.assertTrue(e["profitable"])
        self.assertEqual(notification_kind("in_stock",e,S),"qualified")
        self.assertFalse(economics(P,5.99,[15]*5,S)["profitable"])
    def test_limit(self):
        self.assertFalse(economics(P,27,[100]*5,S)["eligible"])
    def test_sales_dedupe_and_stale(self):
        today=dt.date(2026,12,24)
        base={"product_id":"cube","sale_id":"1","sold_date":"2026-12-22","gross_usd":"35","source_url":"https://www.ebay.com/itm/1"}
        rows=[base,base,{**base,"sale_id":"2","sold_date":"2026-12-01"},{**base,"sale_id":"3","source_url":"https://example.com"}]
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
        a={**p,"stock":"in_stock","economics":economics(p,5,[40]*5,S)}
        b={**p,"id":"other","stock":"in_stock","economics":economics(p,8,[40]*5,S)}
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
        item={"name":"Cube","retailer":"Store","evidence":"Indexed only","url":"https://example.com/product"}
        self.assertEqual(len(research_items({"checked_at":now.isoformat(),"items":[item]},now)),1)
        self.assertEqual(research_items({"checked_at":"2026-12-20T00:00:00Z","items":[item]},now),[])
    def test_blocked_host_cooldown(self):
        now=dt.datetime(2026,12,25,tzinfo=dt.timezone.utc);state={}
        f=Fetcher(state,now);f.backoff("example.com",3600)
        self.assertFalse(Fetcher(state,now).ready("example.com"))
        self.assertTrue(Fetcher(state,now+dt.timedelta(hours=2)).ready("example.com"))

if __name__=="__main__": unittest.main()
