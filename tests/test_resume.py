import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stock_db import db, exright, tradedays


class FakeFetcher:
    def __init__(self, data):
        self.data = data
        self.calls = 0

    def get_json(self, *args):
        self.calls += 1
        return self.data


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'test.db'
        self.conn = db.connect(self.path)
        self.addCleanup(lambda: self.conn.close())

    def event(self):
        return FakeFetcher({'stat': 'OK', 'fields': [
            '股票代號', '恢復買賣日期', '停止買賣前收盤價格', '恢復買賣參考價'],
            'data': [['2330', '114/03/01', '90', '45']]})

    def seed_prices(self):
        self.conn.executemany('INSERT INTO 日頻 (股號, 日期, 收盤價, 還原收盤價) VALUES (?, ?, ?, ?)', [
            ('2330', '2025-01-01', 100, 90),
            ('2330', '2025-02-01', 90, 90),
            ('2330', '2025-03-01', 45, 45)])
        self.conn.execute("INSERT INTO 除權息 VALUES ('2330','2025-02-01',100,90,10,'息')")
        self.conn.commit()

    def test_event_commit_then_restart(self):
        self.seed_prices()
        db.run(self.conn, 'TWTB8U', '2025', lambda: exright.fetch(
            self.conn, self.event(), 'TWTB8U', 2025, dt.date(2025, 12, 31), set()))
        self.conn.close()
        self.conn = db.connect(self.path)
        exright.adjust(self.conn)
        self.assertEqual([r[0] for r in self.conn.execute(
            'SELECT 還原收盤價 FROM 日頻 ORDER BY 日期')], [45, 45, 45])
        exright.adjust(self.conn)
        self.assertEqual(self.conn.execute('SELECT MIN(還原收盤價) FROM 日頻').fetchone()[0], 45)

    def test_event_rollback_preserves_prices(self):
        self.seed_prices()
        exright.fetch(self.conn, self.event(), 'TWTB8U', 2025, dt.date(2025, 12, 31), set())
        self.conn.rollback()
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM 股本變動').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT 還原收盤價 FROM 日頻 ORDER BY 日期').fetchone()[0], 90)

    def calendar(self, fetcher, now, start=dt.date(2026, 9, 1), end=dt.date(2026, 9, 30)):
        with patch.object(tradedays, 'now_taipei', return_value=now):
            return tradedays.trading_days(self.conn, fetcher, start, end)

    def test_no_data_retried_after_rollover(self):
        f = FakeFetcher({'stat': '暫時無資料'})
        self.calendar(f, dt.datetime(2026, 9, 30, 16))
        f.data = {'stat': 'OK', 'data': [['115/09/30']]}
        self.assertEqual(self.calendar(f, dt.datetime(2026, 10, 1, 16)), ['2026-09-30'])
        self.assertEqual(f.calls, 2)

    def test_partial_month_retried_then_cached(self):
        f = FakeFetcher({'stat': 'OK', 'data': [['115/09/29']]})
        self.calendar(f, dt.datetime(2026, 9, 30, 12))
        self.assertEqual(db.statuses(self.conn, 'FMTQIK')['2026-09'], '待更新')
        f.data['data'].append(['115/09/30'])
        self.assertEqual(len(self.calendar(f, dt.datetime(2026, 10, 1, 16))), 2)
        self.calendar(f, dt.datetime(2026, 10, 2, 16))
        self.assertEqual(f.calls, 2)

    def test_legacy_no_data_and_empty_ok_retry(self):
        db.log(self.conn, 'FMTQIK', '2026-09', '無資料', 0)
        f = FakeFetcher({'stat': 'OK', 'data': []})
        self.calendar(f, dt.datetime(2026, 10, 1, 16))
        self.assertEqual(db.statuses(self.conn, 'FMTQIK')['2026-09'], '失敗')
        f.data['data'] = [['115/09/30']]
        self.assertEqual(self.calendar(f, dt.datetime(2026, 10, 2, 16)), ['2026-09-30'])

    def test_saturday_included(self):
        f = FakeFetcher({'stat': 'OK', 'data': [['105/01/29'], ['105/01/30']]})
        result = self.calendar(f, dt.datetime(2026, 10, 1, 16), dt.date(2016, 1, 29), dt.date(2016, 1, 31))
        self.assertEqual(result, ['2016-01-29', '2016-01-30'])


if __name__ == '__main__':
    unittest.main()
