import unittest, datetime as dt
from bundle_monitor import bundle_leads
class BundleTests(unittest.TestCase):
    def test_empty_and_stale(self):
        now=dt.datetime(2026,12,28,tzinfo=dt.timezone.utc)
        self.assertEqual(bundle_leads({}, {}, now, {}),[])
        self.assertEqual(bundle_leads({"schema_version":1,"checked_at":"2020-01-01T00:00:00Z"}, {}, now, {}),[])
