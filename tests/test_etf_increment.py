import sqlite3
import tempfile
import unittest
from stock_db import etf_increment as inc, etf_nav
from stock_db.fetch import Blocked


class IncrementTests(unittest.TestCase):
    def nav_db(self):
        c=sqlite3.connect(':memory:');self.addCleanup(c.close)
        c.execute(etf_nav.SCHEMA)
        c.executescript('''CREATE TABLE ETF日頻(代號 TEXT,市場 TEXT,日期 TEXT,收盤價 REAL);
        CREATE TABLE ETF上櫃日頻(代號 TEXT,日期 TEXT,收盤價 REAL);
        CREATE TABLE ETF交易幣別觀測(代號 TEXT,市場 TEXT,證據日期 TEXT,幣別 TEXT);
        CREATE TABLE ETF折溢價(代號 TEXT,市場 TEXT,日期 TEXT,收盤價 REAL,正式淨值 REAL,幣別 TEXT,收盤折溢價百分比 REAL);
        CREATE TABLE ETF折溢價缺漏(代號 TEXT,市場 TEXT,日期 TEXT,淨值幣別 TEXT,原因 TEXT);''')
        return c

    def test_nav_revision_replaces_derived_premium_without_stale_value(self):
        c=self.nav_db();c.execute("INSERT INTO ETF日頻 VALUES('0050','上市','2026-12-09',100)")
        row=('0050','上市','2026-12-09',100,'TWD',None,None,None,'stamp','source')
        inc.ingest_nav(c,[row]);inc.ingest_nav(c,[row[:3]+(80,)+row[4:]])
        self.assertEqual(c.execute('SELECT 收盤折溢價百分比 FROM ETF折溢價').fetchall(),[(25.0,)])
        c.execute('UPDATE ETF日頻 SET 收盤價=NULL');inc.ingest_nav(c,[row])
        self.assertEqual(c.execute('SELECT * FROM ETF折溢價').fetchall(),[])
        self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF折溢價缺漏').fetchone(),(1,))

    def test_foreign_currency_observation_does_not_extend_to_other_dates(self):
        c=self.nav_db();c.execute("INSERT INTO ETF日頻 VALUES('00625K','上市','2026-12-09',8)")
        c.execute("INSERT INTO ETF交易幣別觀測 VALUES('00625K','上市','2026-12-08','CNY')")
        row=('00625K','上市','2026-12-09',8,'CNY',None,None,None,'stamp','source')
        inc.ingest_nav(c,[row]);self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF折溢價').fetchone(),(0,))
        c.execute("INSERT INTO ETF交易幣別觀測 VALUES('00625K','上市','2026-12-09','CNY')")
        inc.ingest_nav(c,[row]);self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF折溢價').fetchone(),(1,))
        self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF折溢價缺漏').fetchone(),(0,))

    def test_invalidated_scope_preserves_raw_and_revokes_all_adjusted_values(self):
        c=self.nav_db();c.executescript('''CREATE TABLE ETF還原價(代號 TEXT,市場 TEXT,日期 TEXT,累積還原因子 REAL,還原收盤價 REAL,可用 INTEGER);
        CREATE TABLE ETF還原涵蓋(代號 TEXT,市場 TEXT,狀態 TEXT);
        CREATE TABLE ETF還原未完成(代號 TEXT,市場 TEXT,原因 TEXT,檢查時間 TEXT,PRIMARY KEY(代號,市場));
        CREATE TABLE ETF資料缺漏(代號 TEXT,市場 TEXT,首筆行情日 TEXT,末筆行情日 TEXT,官方最後交易日 TEXT,原因 TEXT,還原價可用 INTEGER,PRIMARY KEY(代號,市場));
        INSERT INTO ETF日頻 VALUES('00625K','上市','2026-12-09',8);
        INSERT INTO ETF還原價 VALUES('00625K','上市','2026-12-09',1,8,1);''')
        inc.invalidate(c,'00625K','上市','新事件未知')
        self.assertEqual(c.execute('SELECT 收盤價 FROM ETF日頻').fetchone(),(8.0,))
        self.assertEqual(c.execute('SELECT 可用,還原收盤價 FROM ETF還原價').fetchone(),(0,None))
        self.assertIsNone(c.execute('SELECT 每單位配息 FROM ETF配息資料狀態').fetchone()[0])

    def test_prelisting_nav_is_explicitly_not_a_market_price_gap(self):
        c=self.nav_db();c.execute('CREATE TABLE ETF基本資料(代號 TEXT,市場 TEXT,掛牌日期 TEXT)')
        c.execute("INSERT INTO ETF基本資料 VALUES('00423A','上市','2026-12-10')")
        inc.ingest_nav(c,[('00423A','上市','2026-12-07',10,'TWD',None,None,None,'stamp','source')])
        self.assertEqual(c.execute('SELECT 原因 FROM ETF折溢價缺漏').fetchone(),('掛牌前，不適用當日市場折溢價',))

    def test_stock_only_update_does_not_contact_sources(self):
        c=sqlite3.connect(':memory:');self.addCleanup(c.close)
        with tempfile.TemporaryDirectory() as folder:self.assertIsNone(inc.update(c,'2026-12-09',folder,object()))

    def test_source_block_stops_before_data_updates(self):
        c=self.nav_db()
        class Source:
            calls=0
            def get_html(self,*args,**kw):
                self.calls+=1;raise Blocked('HTTP 429')
        source=Source()
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(Blocked):inc.update(c,'2026-12-09',folder,source)
        self.assertEqual(source.calls,1)
        self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF日頻').fetchone(),(0,))

    def test_listed_parser_rejects_wrong_day_and_partial_ohlc(self):
        fields=['證券代號','開盤價','最高價','最低價','收盤價','成交股數','成交金額']
        data={'stat':'OK','date':'20261209','tables':[{'title':'每日收盤行情','fields':fields,'data':[['0050','100','102','99','101','1000','100000']]}]}
        self.assertEqual(inc.listed_rows(data,'2026-12-09',{'0050'},'url')[0][6],101)
        with self.assertRaises(ValueError):inc.listed_rows(data,'2026-12-10',{'0050'},'url')
        data['tables'][0]['data'][0][1]='200'
        with self.assertRaises(ValueError):inc.listed_rows(data,'2026-12-09',{'0050'},'url')
