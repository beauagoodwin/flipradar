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
if __name__=="__main__": unittest.main()
