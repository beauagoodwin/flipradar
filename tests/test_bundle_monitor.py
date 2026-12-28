import unittest, datetime as dt, json
from pathlib import Path
from unittest.mock import patch
from bundle_monitor import bundle_leads
import monitor
class BundleTests(unittest.TestCase):
    def setUp(self):
        self.now=dt.datetime(2026,12,28,tzinfo=dt.timezone.utc)
        self.settings=json.loads(Path("config.json").read_text())["limits"]
        self.watch=json.loads(Path("watchlist.json").read_text())
        p=self.watch["products"][0]
        self.row=dict(listing_id=p["id"],quantity=4,unit_price=2,inbound_total=0,outbound_total=8,currency="USD",seller_verified=True,seller_name=p["retailer"],evidence="test",fulfillment_evidence="test",sales=[dict(product_id=p["product_id"],quantity=4,verified=True,exact_match=True,completed=True,gross_includes_shipping=True,sealed=True,condition="new",currency="USD",sale_id=str(123456789000+i),source_url="https://www.ebay.com/itm/"+str(123456789000+i),sold_date="2026-12-25",gross_usd=60) for i in range(10)])
    def leads(self):
        return bundle_leads(dict(schema_version=1,checked_at=self.now.isoformat(),items=[self.row]),self.watch,self.now,self.settings)
    def test_positive(self):
        x=self.leads()[0]
        self.assertEqual(x["quantity"],4)
        self.assertEqual(x["economics"]["landed"],8.72)
        self.assertGreater(x["economics"]["profit"],12)
        with patch("monitor.discord",return_value=True) as send:
            monitor.notify(x,x,"sales-lead")
            self.assertIn("Purchase plan",send.call_args.args[2][0]["name"])
    def test_wrong_quantity(self):
        self.row["sales"][0]["quantity"]=1
        self.assertEqual(self.leads(),[])
    def test_duplicate(self):
        self.row["sales"]=[self.row["sales"][0]]*10
        self.assertEqual(self.leads(),[])
    def test_cost(self):
        self.row["unit_price"]=5
        self.assertEqual(self.leads(),[])
    def test_stale(self):
        self.assertEqual(bundle_leads({"schema_version":1,"checked_at":"2020-01-01T00:00:00Z"}, {}, self.now, {}),[])
    def test_malformed(self):
        self.row["sales"]=None
        self.assertEqual(self.leads(),[])
