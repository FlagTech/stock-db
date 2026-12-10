import sqlite3
import unittest

from stock_db.etf_release import review
from stock_db.etf_merge import REQUIRED


class ETFReleaseTests(unittest.TestCase):
    def fixture(self):
        c=sqlite3.connect(':memory:');self.addCleanup(c.close)
        c.executescript('''
        CREATE TABLE ETF涵蓋說明(類別 TEXT PRIMARY KEY,狀態 TEXT,說明 TEXT);
        CREATE TABLE ETF日頻(代號 TEXT PRIMARY KEY,市場 TEXT,日期 TEXT,收盤價 REAL);
        CREATE TABLE ETF上櫃日頻(代號 TEXT PRIMARY KEY,日期 TEXT,收盤價 REAL);
        CREATE TABLE ETF還原涵蓋(代號 TEXT PRIMARY KEY);
        CREATE TABLE ETF還原未完成(代號 TEXT PRIMARY KEY);
        CREATE TABLE ETF還原價(代號 TEXT PRIMARY KEY,市場 TEXT,日期 TEXT,累積還原因子 REAL,還原收盤價 REAL,可用 INTEGER);
        CREATE TABLE ETF正式淨值(代號 TEXT PRIMARY KEY,每單位淨值 REAL,幣別 TEXT,公告時間 TEXT);
        CREATE TABLE ETF折溢價(代號 TEXT PRIMARY KEY);
        INSERT INTO ETF日頻 VALUES('0050','上市','2026-12-08',100);
        INSERT INTO ETF還原價 VALUES('0050','上市','2026-12-08',1,100,1);
        INSERT INTO ETF正式淨值 VALUES('0050',100,'TWD',NULL);
        ''')
        c.executemany('INSERT INTO ETF涵蓋說明 VALUES(?,?,?)',[(k,'驗證完成','已核對，歷史限制詳來源') for k in REQUIRED])
        return c

    def test_stock_only_and_partial_etf(self):
        c=sqlite3.connect(':memory:');self.addCleanup(c.close)
        self.assertIsNone(review(c))
        c.execute('CREATE TABLE ETF候選(代號 TEXT)')
        with self.assertRaisesRegex(ValueError,'缺少必要表'):review(c)

    def test_pending_coverage_or_adjustment_blocks_release(self):
        c=self.fixture();c.execute('UPDATE ETF涵蓋說明 SET 狀態="部分驗證" WHERE 類別="歷史商品涵蓋"')
        with self.assertRaisesRegex(ValueError,'歷史商品涵蓋'):review(c)
        c.execute('UPDATE ETF涵蓋說明 SET 狀態="驗證完成"');c.execute('INSERT INTO ETF還原未完成 VALUES("00838B")')
        with self.assertRaisesRegex(ValueError,'還原未完成'):review(c)

    def test_metadata_preserves_missing_nav_publication_time_and_extra_evidence_counts(self):
        c=self.fixture();c.execute('CREATE TABLE ETF來源證據(代號 TEXT PRIMARY KEY)');c.execute('INSERT INTO ETF來源證據 VALUES("0050")')
        result=review(c)
        self.assertEqual(result['tables']['ETF來源證據'],1)
        self.assertEqual(result['coverage']['淨值涵蓋說明']['status'],'驗證完成')
        self.assertIsNone(c.execute('SELECT 公告時間 FROM ETF正式淨值').fetchone()[0])

    def test_invalid_prices_or_currency_rejected_but_unavailable_null_preserved(self):
        c=self.fixture();c.execute('UPDATE ETF還原價 SET 還原收盤價=NULL')
        with self.assertRaisesRegex(ValueError,'可用標記'):review(c)
        c.execute('UPDATE ETF還原價 SET 可用=0');self.assertIsNotNone(review(c))
        c.execute('UPDATE ETF正式淨值 SET 幣別=NULL')
        with self.assertRaisesRegex(ValueError,'淨值或幣別'):review(c)

    def test_null_primary_key_rejected(self):
        c=self.fixture();c.execute("INSERT INTO ETF日頻 VALUES(NULL,'上市','2026-12-08',100)")
        with self.assertRaisesRegex(ValueError,'主鍵有缺值'):review(c)

    def test_available_adjustment_requires_same_day_source_close(self):
        c=self.fixture();c.execute('UPDATE ETF日頻 SET 收盤價=NULL')
        with self.assertRaisesRegex(ValueError,'缺少當日有效原始收盤價'):review(c)
        c.execute('DELETE FROM ETF日頻')
        with self.assertRaisesRegex(ValueError,'缺少當日有效原始收盤價'):review(c)
        c.execute('UPDATE ETF還原價 SET 可用=0,還原收盤價=NULL')
        self.assertIsNotNone(review(c))

    def test_adjustment_matches_factor_for_listed_and_otc_sources(self):
        c=self.fixture();c.execute('UPDATE ETF還原價 SET 累積還原因子=0.5')
        with self.assertRaisesRegex(ValueError,'還原因子不符'):review(c)
        c.execute('UPDATE ETF還原價 SET 還原收盤價=50');self.assertIsNotNone(review(c))
        c.execute('DELETE FROM ETF日頻');c.execute("INSERT INTO ETF上櫃日頻 VALUES('0050','2026-12-08',100)")
        c.execute("UPDATE ETF還原價 SET 市場='上櫃'");self.assertIsNotNone(review(c))
        c.execute("UPDATE ETF上櫃日頻 SET 日期='2026-12-07'")
        with self.assertRaisesRegex(ValueError,'缺少當日有效原始收盤價'):review(c)

    def test_declared_missingness_allows_only_unavailable_unresolved_codes(self):
        c=self.fixture()
        c.execute("UPDATE ETF涵蓋說明 SET 狀態='部分驗證' WHERE 類別='還原價'")
        c.execute('CREATE TABLE ETF發布限制(類別 TEXT PRIMARY KEY,缺漏說明 TEXT,接受依據 TEXT)')
        c.execute("INSERT INTO ETF發布限制 VALUES('還原價','部分商品歷史口徑未知','使用者同意標示缺漏合併')")
        c.execute('CREATE TABLE ETF資料缺漏(代號 TEXT,市場 TEXT,原因 TEXT)')
        c.execute("INSERT INTO ETF還原未完成 VALUES('0050')")
        # Real staging has a market column; retain this fixture's other tests.
        c.execute('ALTER TABLE ETF還原未完成 ADD COLUMN 市場 TEXT')
        c.execute("UPDATE ETF還原未完成 SET 市場='上市'")
        with self.assertRaisesRegex(ValueError,'缺少明示缺漏'):review(c)
        c.execute("INSERT INTO ETF資料缺漏 VALUES('0050','上市','配息未知')")
        with self.assertRaisesRegex(ValueError,'不得提供可用還原價'):review(c)
        c.execute('UPDATE ETF還原價 SET 可用=0,還原收盤價=NULL')
        result=review(c)
        self.assertEqual(result['completeness'],'已標示缺漏')
        c.execute("UPDATE ETF發布限制 SET 接受依據=''")
        with self.assertRaisesRegex(ValueError,'尚未完成驗證'):review(c)
