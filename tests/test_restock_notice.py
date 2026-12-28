import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from restock_notice import ingest, fresh_notice, max_landed, evaluate, cached_rows
from monitor import economics, stock_signal

ROOT=Path(__file__).resolve().parent.parent
W=json.loads((ROOT/'watchlist.json').read_text())
S=json.loads((ROOT/'config.json').read_text())['limits']
P=next(p for p in W['products'] if p['id']=='needoh-candy-swirl-target')
NOW=dt.datetime(2026,12,28,18,tzinfo=dt.timezone.utc)
PID=P['product_id']
def notice(**kw):
    return {'listing_id':P['id'],'observed_at':NOW.isoformat(),'notice_id':'a'*64,**kw}
def comps(n=10):
    return [{'product_id':PID,'gross_usd':40,'sold_date':(NOW.date()-dt.timedelta(days=i)).isoformat(),
             'source_url':'https://www.ebay.com/itm/'+str(123456789000+i),'sale_id':str(123456789000+i)} for i in range(n)]

class RestockTest(unittest.TestCase):
    def test_fresh_notice_never_grants_availability(self):
        state={}
        self.assertEqual(ingest(json.dumps([notice()]),W,state,NOW,S),1)
        self.assertTrue(fresh_notice(P,state,NOW,S))
        self.assertEqual(stock_signal(P,{},[],state,None,NOW,S)['stock'],'manual')
        self.assertEqual(ingest(json.dumps([notice()]),W,state,NOW,S),0)
        self.assertFalse(fresh_notice(P,state,NOW+dt.timedelta(minutes=41),S))
    def test_malformed_or_unlocked_notice_rejected(self):
        bad=[notice(listing_id='unknown'),notice(price=1),notice(stock='in_stock'),
             notice(listing_id='needoh-nice-cube-blue-walmart'),notice(notice_id='no'),
             notice(observed_at=(NOW-dt.timedelta(hours=2)).isoformat()),
             notice(observed_at=(NOW+dt.timedelta(minutes=1)).isoformat())]
        self.assertEqual(ingest(json.dumps(bad),W,{},NOW,S),0)
        with self.assertRaises(ValueError): ingest('{}',W,{},NOW,S)
    def test_sales_gate_and_ceiling(self):
        self.assertIsNone(max_landed(comps(9),P,S,NOW.date()))
        self.assertIsNone(max_landed([{**x,'gross_usd':1} for x in comps()],P,S,NOW.date()))
        cap=max_landed(comps(),P,S,NOW.date())
        self.assertGreater(cap,0)
        self.assertLessEqual(cap,S['max_unit_cost'])
        money=economics({**P,'inbound':0},cap/(1+S['purchase_tax']),[40]*10,S,10)
        self.assertTrue(money['profitable'])
    def test_no_notice_alert_without_demand(self):
        state={}
        ingest(json.dumps([notice()]),W,state,NOW,S)
        with patch('monitor.discord') as notify:
            self.assertEqual(evaluate(W,state,[],NOW,S),(1,0,0))
            notify.assert_not_called()
    def test_qualified_cue_is_not_confirmed_profit_and_deduplicates(self):
        state={}
        ingest(json.dumps([notice()]),W,state,NOW,S)
        with patch('monitor.discord',return_value=True) as notify:
            self.assertEqual(evaluate(W,state,comps(),NOW,S),(1,1,0))
            self.assertIn('CHECK ONLY',notify.call_args.args[1])
            self.assertIn('NOT verified',notify.call_args.args[2][0]['value'])
            self.assertEqual(evaluate(W,state,comps(),NOW,S),(1,0,0))
            notify.assert_called_once()
    def test_no_api_needed_to_load_cached_rows(self):
        with patch('monitor.OPENER.open',side_effect=AssertionError('network')):
            self.assertIsInstance(cached_rows(ROOT,NOW.date()),list)
