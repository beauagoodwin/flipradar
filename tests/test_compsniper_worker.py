import datetime as dt
import unittest
from compsniper_worker import classify, sale_row, reserve, allowance, APIError
TODAY=dt.date(2026,12,28)
CANDY="needoh-nice-cube-candy-swirl"
REGULAR="needoh-nice-cube"
def item(**update):
    x={"listingType":"sold","title":"Schylling NeeDoh Nice Cube Candy Swirl Pink White New Sealed",
       "soldCurrency":"USD","conditionId":1000,"shippingType":"free","shippingPrice":"0.00",
       "bestOfferAccepted":False,"soldPrice":"23.00","itemId":"123456789012",
       "url":"https://www.ebay.com/itm/123456789012","endedAt":"2026-12-25T00:00:00Z"}
    x.update(update)
    return x
class CompTest(unittest.TestCase):
    def test_variant(self):
        self.assertEqual(classify(CANDY,item()["title"]),1)
        self.assertIsNone(classify(REGULAR,item()["title"]))
        self.assertIsNone(classify(REGULAR,"NeeDoh Nice Cube Blue New"))
        self.assertEqual(classify("needoh-nice-cube-blue","NeeDoh Nice Cube Blue New"),1)
        for title in ["NeeDoh Nice Cube choose color", "NeeDoh Nice Cube and Gumdrop", "NeeDoh Nice Cube bulk", "NeeDoh Nice Cube 4 pack"]:
            self.assertIsNone(classify(REGULAR,title))
    def test_bundle(self):
        self.assertEqual(classify(CANDY,"NeeDoh Nice Cube Candy Swirl 4 pack sealed"),4)
        for t in ["NeeDoh Nice Cube Candy Swirl 4 pack new", "NeeDoh Nice Cube Candy Swirl 4 pack sealed lot of 5", "NeeDoh Nice Cube Candy Swirl bundle of 7 sealed"]:
            self.assertIsNone(classify(CANDY,t))
        self.assertIsNone(classify("needoh-nice-ice-baby","NeeDoh Nice Ice Baby 4 pack sealed"))
    def test_sale(self):
        self.assertEqual(sale_row(CANDY,item(),TODAY)["gross_usd"],23)
        for changes in [{"listingType":"active"},{"endedAt":"2026-09-01"},{"endedAt":"2026-12-29"},
                        {"conditionId":3000,"condition":"New"},{"shippingType":"pickup"},
                        {"soldCurrency":"GBP"},{"bestOfferAccepted":True},{"url":"https://www.ebay.com/sch/i.html"}]:
            self.assertIsNone(sale_row(CANDY,item(**changes),TODAY))
        self.assertEqual(sale_row(CANDY,item(bestOfferAccepted=True,acceptedOfferPriceStatus="found",acceptedOfferPriceCurrency="USD",acceptedOfferPrice="14.00"),TODAY)["gross_usd"],14)
    def test_paid_shipping_floor(self):
        r=sale_row(CANDY,item(shippingType="paid",shippingPrice="9.95"),TODAY)
        self.assertEqual(r["gross_usd"],23)
        self.assertFalse(r["gross_includes_shipping"])
        self.assertEqual(r["price_basis"],"item_only_lower_bound")
        self.assertEqual(r["source"],"compsniper")
    def test_quota(self):
        state={"schema_version":1,"reservations":[],"history":{}}
        watch={"products":[{"product_id":p,"name":p} for p in [REGULAR,CANDY,"needoh-dream-drop","needoh-gumdrop"]]}
        self.assertEqual(len(reserve(state,watch,TODAY,"1-1",True)),1)
        self.assertEqual(reserve(state,watch,TODAY,"1-1",True),[])
        state["smoke_done"]=True
        self.assertEqual(len(reserve(state,watch,TODAY,"2-1")),2)
        self.assertEqual(reserve(state,watch,TODAY,"3-1"),[])
        self.assertEqual(allowance({"plan":"basic","quota":100,"remaining":12},{}),2)
        self.assertEqual(allowance({"plan":"basic","quota":100,"remaining":3},{}),0)
        with self.assertRaises(APIError):allowance({"plan":"starter","quota":2000,"remaining":12},{})
