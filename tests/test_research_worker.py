import unittest
from datetime import date
from research_worker import queue,plan,merge_cache
class WorkerTests(unittest.TestCase):
    def test_broad_and_quota(self):
        w={"products":[{"product_id":str(i),"name":"toy","url":"https://example.com"} for i in range(25)]}
        self.assertEqual(len(queue(w)),25)
        self.assertEqual(len(plan(w,[],{},date(2026,12,28),89)["optional_api_queries"]),1)
        self.assertEqual(len(plan(w,[],{},date(2026,12,28),90)["optional_api_queries"]),0)
    def test_cache(self):
        x=dict(product_id="toy",quantity=4,sale_id="123456789012",source_url="https://www.ebay.com/itm/123456789012",sold_date="2026-12-25",gross_usd=40,condition="new",currency="USD",verified=True,exact_match=True,completed=True,gross_includes_shipping=True,sealed=True)
        self.assertEqual(len(merge_cache([x],[x],date(2026,12,28))),1)
        self.assertEqual(merge_cache([x],[{**x,"quantity":3}],date(2026,12,28)),[])
        self.assertEqual(merge_cache([x],[],date(2027,3,1)),[])
