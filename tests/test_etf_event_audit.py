import unittest
from stock_db.etf_event_audit import classify_distribution


class EventAuditTests(unittest.TestCase):
    def test_official_termination_excludes_post_listing_cash(self):
        self.assertEqual(classify_distribution('0080','2015-12-10',5.3833,None,
                         termination_date='2015-12-09'),'終止上市後不適用')
        self.assertEqual(classify_distribution('0080','2015-12-08',5.3833,None,
                         termination_date='2015-12-09'),'缺少官方計算紀錄')

    def test_last_observed_quote_does_not_establish_delisting(self):
        self.assertEqual(classify_distribution('0080','2015-12-10',5.3833,None),
                         '缺少官方計算紀錄')

    def test_otc_evidence_requires_same_amount(self):
        self.assertEqual(classify_distribution('00687B','2021-01-19',.19,None,otc_amount=.19),
                         '市場不適用已核對')
        self.assertEqual(classify_distribution('00687B','2021-01-19',.19,None,otc_amount=.2),
                         '缺少官方計算紀錄')

    def test_currency_amount_difference_not_automatically_converted(self):
        self.assertEqual(classify_distribution('00774C','2019-10-23',.34,.0777),
                         '金額差異待查')
