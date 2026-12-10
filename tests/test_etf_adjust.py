import unittest

from stock_db.etf_adjust import backward_prices


class ETFAdjustmentTests(unittest.TestCase):
    def test_official_basis_adjusts_factor_without_filling_null_close(self):
        quotes=[('2025-01-02',100),('2025-01-03',None),('2025-01-06',98)]
        out=backward_prices(quotes,[('2025-01-06',2)],[],event_coverage_verified=True,
                            official_cash_bases={'2025-01-06':100})
        self.assertEqual(out[0][2],98)
        self.assertIsNone(out[1][2])
        self.assertEqual(out[1][1],0.98)

    def test_official_basis_cannot_override_observed_close_or_unrelated_event(self):
        quotes=[('2025-01-02',100),('2025-01-03',98)]
        for bases in [{'2025-01-03':99},{'2025-01-02':100},{'2025-01-03':float('nan')}, {'2025-01-03':0}]:
            with self.assertRaises(ValueError):
                backward_prices(quotes,[('2025-01-03',2)],[],event_coverage_verified=True,official_cash_bases=bases)

    def test_cash_and_split_preserve_continuity(self):
        result = backward_prices(
            [('2025-01-02', 100), ('2025-01-03', 98), ('2025-01-06', 24.5)],
            [('2025-01-03', 2)], [('2025-01-06', 4)], event_coverage_verified=True)
        for _, _, price in result:
            self.assertAlmostEqual(price, 24.5)
        self.assertEqual(result[-1][1], 1)

    def test_reverse_split_uses_new_units_per_old_unit(self):
        result = backward_prices([('2025-01-02', 2), ('2025-01-03', 12)], [],
                                 [('2025-01-03', 1 / 6)], event_coverage_verified=True)
        self.assertAlmostEqual(result[0][2], 12)

    def test_partial_coverage_is_rejected(self):
        with self.assertRaises(ValueError):
            backward_prices([('2025-01-02', 100)], [], [])

    def test_missing_close_stays_missing_and_cannot_be_cash_basis(self):
        quotes = [('2025-01-02', 100), ('2025-01-03', None), ('2025-01-06', 25)]
        result = backward_prices(quotes, [], [('2025-01-06', 4)], event_coverage_verified=True)
        self.assertEqual(result[0][2], 25)
        self.assertIsNone(result[1][2])
        with self.assertRaises(ValueError):
            backward_prices(quotes, [('2025-01-06', 1)], [], event_coverage_verified=True)

    def test_ambiguous_events_and_missing_prices_are_rejected(self):
        for quotes, cash, splits in [
            ([('2025-01-02', None)], [], []),
            ([('2025-01-02', 100)], [('2025-01-03', 2)], []),
            ([('2025-01-02', 100)], [('2025-01-02', 2)], [('2025-01-02', 4)]),
            ([('2025-01-02', 100), ('2025-01-03', 1)], [('2025-01-03', 100)], []),
        ]:
            with self.subTest(quotes=quotes, cash=cash, splits=splits):
                with self.assertRaises(ValueError):
                    backward_prices(quotes, cash, splits, event_coverage_verified=True)
