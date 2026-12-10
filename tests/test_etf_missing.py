import sqlite3
import unittest
from stock_db.etf_missing import record_unknown


class MissingDistributionTests(unittest.TestCase):
    def test_unknown_is_null_and_preserves_official_event(self):
        with sqlite3.connect(':memory:') as c:
            c.execute('CREATE TABLE ETF配息(代號 TEXT,金額 REAL)')
            c.execute("INSERT INTO ETF配息 VALUES('00774C',0.6)")
            record_unknown(c,'00774C','上市','2019-08-28','2023-02-14',
                           '歷史換匯口徑未核實','2026-12-10T00:00:00+00:00')
            self.assertEqual(c.execute('SELECT 狀態,每單位配息 FROM ETF配息資料狀態').fetchone(),('未知',None))
            self.assertEqual(c.execute('SELECT 金額 FROM ETF配息').fetchone(),(0.6,))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute('UPDATE ETF配息資料狀態 SET 每單位配息=0')

    def test_invalid_range_rejected_before_write(self):
        with sqlite3.connect(':memory:') as c:
            with self.assertRaises(ValueError):
                record_unknown(c,'00774C','上市','2023-02-14','2019-08-28','未知','now')
            self.assertFalse(c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
