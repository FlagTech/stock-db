import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from stock_db.etf_events import import_verified_splits


class EventTests(unittest.TestCase):
    def event(self):
        return {'代號':'0050','最後交易日':'2025-06-10','停牌起日':'2025-06-11',
                '停牌迄日':'2025-06-17','恢復交易日':'2025-06-18',
                '新單位對舊單位比例':4,'官方恢復買賣參考價':47.16,'來源':'https://www.twse.com.tw/example'}

    def test_idempotent_and_partial_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'events.json';p.write_text(json.dumps({'分割':[self.event()]}))
            c=sqlite3.connect(':memory:')
            import_verified_splits(c,p);import_verified_splits(c,p)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM ETF分割').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT 狀態 FROM ETF涵蓋說明').fetchone()[0],'部分')

    def test_bad_event_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=self.event();r['新單位對舊單位比例']=0
            p=Path(tmp)/'events.json';p.write_text(json.dumps({'分割':[r]}))
            with self.assertRaises(ValueError):import_verified_splits(sqlite3.connect(':memory:'),p)


class DividendTests(unittest.TestCase):
    def test_historical_code_kept_and_unknown_amount_excluded(self):
        from stock_db.etf_events import dividend_rows
        d={'status':'ok','fields':['證券代號','證券簡稱','除息交易日'],
           'data':[['OLD','歷史ETF','112年01月02日','112年01月03日','112年01月10日','1.2'],
                   ['0050','ETF','112年01月02日','112年01月03日','112年01月10日',None]]}
        r=dividend_rows(d,'2013-01-01','2026-12-02','url')
        self.assertEqual(len(r),1);self.assertEqual(r[0][0],'OLD')

    def test_conflicting_cash_rejected(self):
        from stock_db.etf_events import dividend_rows
        r=['0050','ETF','112年01月02日','112年01月03日','112年01月10日','1.2']
        d={'status':'ok','fields':['證券代號','證券簡稱','除息交易日'],'data':[r,r[:-1]+['2.0']]}
        with self.assertRaises(ValueError):dividend_rows(d,'2013-01-01','2026-12-02','url')
