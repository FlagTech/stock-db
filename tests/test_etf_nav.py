import sqlite3
import unittest

from stock_db.etf_nav import FUTURES_SOURCE, futures_snapshot_rows, import_snapshot, snapshot_rows


HEADER = '日期,受益憑證代號,基金淨值,幣別,基金代號,基金統編\n'
STAMP = '2026-12-05T09:33:00+00:00'


class NavTests(unittest.TestCase):
    def test_preserves_distinct_nav_dates_currency_and_unknown_publication(self):
        rows = snapshot_rows(HEADER +
            '20261203,00679B,26.0805,TWD,F1,001\n'
            '20261204,0050,96.44,TWD,F2,002\n'
            '20261203,00657K,17.2,USD,F3,003\n'
            '20261204,T123,100,TWD,F4,004\n',
            {'00679B': '上櫃', '0050': '上市', '00657K': '上市'}, STAMP)
        self.assertEqual([r[2] for r in rows], ['2026-12-03', '2026-12-04', '2026-12-03'])
        self.assertEqual(rows[2][4], 'USD')
        self.assertTrue(all(r[7] is None for r in rows))
        self.assertEqual(len(rows), 3)

    def test_refuses_ambiguous_dates_invalid_values_and_conflicts(self):
        for body in ['12/03,0050,1,TWD,F1,1\n',
                     '20261203,0050,nan,TWD,F1,1\n',
                     '20261203,0050,-1,TWD,F1,1\n',
                     '20261203,0050,1,TWD,F1,1\n20261203,0050,2,TWD,F1,1\n']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                snapshot_rows(HEADER + body, {'0050': '上市'}, STAMP)

    def test_rejects_entire_snapshot_before_mutating_existing_data(self):
        c = sqlite3.connect(':memory:')
        good = HEADER + '20261203,0050,1,TWD,F1,1\n'
        import_snapshot(c, good, {'0050': '上市'}, STAMP)
        with self.assertRaises(ValueError):
            import_snapshot(c, good + '20261204,0050,nan,TWD,F1,1\n', {'0050': '上市'}, STAMP)
        self.assertEqual(c.execute('SELECT count(*),每單位淨值 FROM ETF正式淨值').fetchone(), (1, 1.0))
        c.close()

    def test_futures_uses_nav_date_instead_of_export_date(self):
        text = ('資料日期,基金代碼,基金名稱,計價幣別,淨值,淨值日\n'
                '20261205,00635U,ETF,TWD,42.17,20261105\n'
                '20261205,TT502Y,非ETF基金,TWD,16.72,20261105\n')
        rows = futures_snapshot_rows(text, {'00635U': '上市'}, STAMP)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], '2026-11-05')
        self.assertIsNone(rows[0][7])
        self.assertEqual(rows[0][9], FUTURES_SOURCE)

class FuturesApiTests(unittest.TestCase):
    def row(self):
        return {'\ufeff資料日期':'20261209','基金代碼':'00635U','基金名稱':'ETF','計價幣別':'TWD','淨值':'42.17','淨值日':'20261208'}

    def test_official_bom_key_and_distinct_dates_preserve_source(self):
        from stock_db.etf_nav import futures_api_rows,FUTURES_API_SOURCE
        rows=futures_api_rows([self.row(),{**self.row(),'基金代碼':'TT502Y'}],{'00635U':'上市'},STAMP)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0][2],'2026-12-08')
        self.assertEqual(rows[0][9],FUTURES_API_SOURCE)
        self.assertIsNone(rows[0][7])

    def test_malformed_json_schema_and_conflicting_bom_key_rejected(self):
        from stock_db.etf_nav import futures_api_rows
        for data in [[],{},[None],[{**self.row(),'資料日期':'20261208'}],[{**self.row(),'淨值':None}]]:
            with self.subTest(data=data),self.assertRaises(ValueError):futures_api_rows(data,{'00635U':'上市'},STAMP)

    def test_invalid_nav_dates_and_conflicting_observations_rejected(self):
        from stock_db.etf_nav import futures_api_rows
        for data in [[{**self.row(),'淨值日':'12/08'}],[{**self.row(),'淨值':'nan'}],[self.row(),{**self.row(),'淨值':'44'}]]:
            with self.subTest(data=data),self.assertRaises(ValueError):futures_api_rows(data,{'00635U':'上市'},STAMP)
