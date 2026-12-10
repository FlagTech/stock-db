import unittest

from stock_db.etf_tpex_events import dividend_rows


class TPExDistributionTests(unittest.TestCase):
    def row(self, **changes):
        r = dict(stockNo='006201', stockName='ETF', divDate='102年11月25日',
                 inBaseDate='102年12月01日', inDate='102年12月10日', amount='0.3')
        return r | changes

    def test_unannounced_and_out_of_range_are_not_filled(self):
        rows, excluded = dividend_rows([self.row(), self.row(amount=''),
                                       self.row(divDate='190年06月16日')],
                                      '2013-01-01', '2026-12-02', 'source')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:5], ('2013-11-25', '2013-12-01', '2013-12-10', 0.3))
        self.assertEqual({r['reason'] for r in excluded},
                         {'cash_not_announced', 'outside_requested_range'})

    def test_conflicting_values_stop_import(self):
        with self.assertRaises(ValueError):
            dividend_rows([self.row(), self.row(amount='0.4')],
                          '2013-01-01', '2026-12-02', 'source')

    def test_unknown_schema_rejected(self):
        with self.assertRaises(ValueError):
            dividend_rows({'error': 'denied'}, '2013-01-01', '2026-12-02', 'source')
