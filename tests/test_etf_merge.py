import sqlite3
import tempfile
import unittest
from pathlib import Path
from stock_db.etf_merge import merge,REQUIRED


class MergeTests(unittest.TestCase):
    def setup_dbs(self, folder):
        s,e,o=[Path(folder)/x for x in ['stock.db','etf.db','new.db']]
        with sqlite3.connect(s) as c:c.execute('CREATE TABLE 股票(代號 TEXT PRIMARY KEY)');c.execute("INSERT INTO 股票 VALUES('2330')")
        with sqlite3.connect(e) as c:
            c.executescript('''
            CREATE TABLE ETF涵蓋說明(類別 TEXT PRIMARY KEY,狀態 TEXT,說明 TEXT);
            CREATE TABLE ETF日頻(代號 TEXT PRIMARY KEY,市場 TEXT,日期 TEXT,收盤價 REAL);
            INSERT INTO ETF日頻 VALUES('0050','上市','2026-12-09',100);
            CREATE TABLE ETF上櫃日頻(代號 TEXT PRIMARY KEY,日期 TEXT,收盤價 REAL);
            CREATE TABLE ETF還原涵蓋(代號 TEXT PRIMARY KEY);
            CREATE TABLE ETF還原未完成(代號 TEXT PRIMARY KEY);
            CREATE TABLE ETF還原價(代號 TEXT PRIMARY KEY,市場 TEXT,日期 TEXT,累積還原因子 REAL,還原收盤價 REAL,可用 INTEGER);
            INSERT INTO ETF還原價 VALUES('0050','上市','2026-12-09',1,100,1);
            CREATE TABLE ETF正式淨值(代號 TEXT PRIMARY KEY,每單位淨值 REAL,幣別 TEXT);
            INSERT INTO ETF正式淨值 VALUES('0050',100,'TWD');
            CREATE TABLE ETF折溢價(代號 TEXT PRIMARY KEY);
            ''')
            c.executemany('INSERT INTO ETF涵蓋說明 VALUES(?,?,?)',[(x,'驗證完成','來源已核對') for x in REQUIRED])
        return s,e,o

    def test_incomplete_stage_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as f:
            s,e,o=self.setup_dbs(f)
            with sqlite3.connect(e) as c:c.execute("UPDATE ETF涵蓋說明 SET 狀態='部分' WHERE 類別='分割事件'")
            with self.assertRaises(ValueError):merge(s,e,o)
            self.assertFalse(o.exists())

    def test_merge_preserves_sources_and_constraints(self):
        with tempfile.TemporaryDirectory() as f:
            s,e,o=self.setup_dbs(f);before=s.read_bytes();merge(s,e,o)
            self.assertEqual(s.read_bytes(),before)
            with sqlite3.connect(o) as c:
                self.assertEqual(c.execute('SELECT * FROM 股票').fetchall(),[('2330',)])
                self.assertEqual(c.execute('SELECT 代號 FROM ETF日頻').fetchall(),[('0050',)])
                with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO ETF日頻(代號) VALUES('0050')")

    def test_complete_labels_cannot_bypass_pending_or_invalid_prices(self):
        for mutation, message in [
            ("INSERT INTO ETF還原未完成 VALUES('00774C')", '還原未完成'),
            ('UPDATE ETF還原價 SET 還原收盤價=99', '還原因子不符'),
        ]:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as f:
                s,e,o=self.setup_dbs(f)
                with sqlite3.connect(e) as c:c.execute(mutation)
                before=(s.read_bytes(),e.read_bytes())
                with self.assertRaisesRegex(ValueError,message):merge(s,e,o)
                self.assertFalse(o.exists())
                self.assertEqual((s.read_bytes(),e.read_bytes()),before)
