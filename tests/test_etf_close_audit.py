import unittest
from stock_db.etf_close_audit import listed_evidence


class CloseAuditTests(unittest.TestCase):
    def payload(self, close='--'):
        return dict(date='20260102', stat='OK', tables=[dict(
            title='每日收盤行情', fields=['證券代號', '收盤價'], data=[['0050', close]])])

    def test_source_null_is_preserved_and_later_price_is_flagged(self):
        rows = listed_evidence(self.payload(), '2026-01-02', {'0050'}, 'url')
        self.assertEqual(rows[0][3:5], ('原始來源未提供收盤價', '--'))
        rows = listed_evidence(self.payload('123'), '2026-01-02', {'0050'}, 'url')
        self.assertEqual(rows[0][3], '來源現提供收盤價，待核對更新')

    def test_wrong_date_or_missing_security_rejected(self):
        for day, codes in [('2026-01-03', {'0050'}), ('2026-01-02', {'0050', '0056'})]:
            with self.assertRaises(ValueError):
                listed_evidence(self.payload(), day, codes, 'url')
