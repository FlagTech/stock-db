import unittest

from stock_db.etf_premium import premiums


class PremiumTests(unittest.TestCase):
    def test_exact_date_and_currency_match(self):
        rows, missing = premiums([('0050', '上市', '2026-12-04', 100, 'TWD')],
                                 [('0050', '上市', '2026-12-04', 101)], {})
        self.assertAlmostEqual(rows[0][-1], 1)
        self.assertEqual(missing, [])

    def test_no_previous_close_or_currency_conversion(self):
        navs = [('0050', '上市', '2026-12-04', 100, 'TWD'),
                ('00687C', '上櫃', '2026-12-04', 30, 'USD')]
        rows, missing = premiums(navs, [('0050', '上市', '2026-12-03', 100),
                                       ('00687C', '上櫃', '2026-12-04', 30)], {})
        self.assertEqual(rows, [])
        self.assertEqual(len(missing), 2)
        rows, _ = premiums(navs[1:], [('00687C', '上櫃', '2026-12-04', 30.3)],
                           {('00687C', '上櫃'): 'USD'})
        self.assertAlmostEqual(rows[0][-1], 1)

    def test_null_close_and_duplicate_or_invalid_values(self):
        nav = [('0050', '上市', '2026-12-04', 100, 'TWD')]
        rows, missing = premiums(nav, [('0050', '上市', '2026-12-04', None)], {})
        self.assertEqual(rows, []); self.assertEqual(len(missing), 1)
        with self.assertRaises(ValueError):
            premiums(nav, [('0050', '上市', '2026-12-04', 100)]*2, {})
        with self.assertRaises(ValueError):
            premiums([('0050', '上市', '2026-12-04', 0, 'TWD')], [], {})
