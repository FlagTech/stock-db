import unittest
from stock_db.etf_tpex_events import supplemental_distributions


class SupplementTests(unittest.TestCase):
    def test_official_event_preserved_without_inventing_payment_dates(self):
        rows=supplemental_distributions([
            ('00687B','2019-01-17',39.73,39.45,.28,'息','https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ')],[])
        self.assertEqual(rows[0][0:6],('00687B','上櫃','2019-01-17',None,None,.28))

    def test_existing_event_is_not_overwritten_even_if_amount_differs(self):
        rows=supplemental_distributions([
            ('00687B','2019-01-17',39.73,39.45,.28,'息','https://www.tpex.org.tw/source')],
            [('00687B','2019-01-17',None,None,.27,'https://info.tpex.org.tw/')])
        self.assertEqual(rows,[])

    def test_conflicting_event_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'Conflicting'):
            supplemental_distributions([
                ('00687B','2019-01-17',39.73,39.45,.28,'息','https://www.tpex.org.tw/source'),
                ('00687B','2019-01-17',39.73,39.45,.29,'息','https://www.tpex.org.tw/source')],[])
