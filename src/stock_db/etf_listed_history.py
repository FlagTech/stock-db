"""Recover historical ETFs omitted by the current listed registry; preserve candidates."""
import argparse
import fcntl
import json
import sqlite3
from pathlib import Path
from .fetch import Fetcher
from .parse import to_float,to_int
from .etf_build import ROOT


def run(base,end):
    with (ROOT/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        c=sqlite3.connect(ROOT/'etf.db')
        c.execute('''CREATE TABLE IF NOT EXISTS ETF上市歷史候選(代號 TEXT,日期 TEXT,名稱 TEXT,原始欄位JSON TEXT,來源 TEXT,PRIMARY KEY(代號,日期))''')
        # Official TWSE ETF distribution records identify historic listed ETFs.
        codes={r[0] for r in c.execute("SELECT 代號 FROM ETF基本資料 WHERE 市場='上市' UNION SELECT 代號 FROM ETF配息")}
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ETF歷史分類證據'").fetchone():
            codes.update(r[0] for r in c.execute("SELECT 代號 FROM ETF歷史分類證據 WHERE 市場='上市' AND 分類='ETF'"))
        with sqlite3.connect(Path(base).resolve().as_uri()+'?mode=ro',uri=True) as b:
            days=[r[0] for r in b.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ? ORDER BY 日期',('2013-01-01',end))]
        done={r[0] for r in c.execute("SELECT 日期 FROM ETF抓取紀錄 WHERE 來源='TWSE_ETF_HISTORY'")};f=Fetcher()
        for i,day in enumerate(days,1):
            if day in done:continue
            url='https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date='+day.replace('-','')+'&type=ALLBUT0999&response=json'
            d=f.get_json(url,'上市ETF歷史涵蓋 '+day)
            if d.get('date')!=day.replace('-','') or d.get('stat')!='OK':raise ValueError('Wrong historical listed response')
            tables=[t for t in d.get('tables',[]) if '每日收盤行情' in (t.get('title') or '')]
            if len(tables)!=1:raise ValueError('Missing listed historical table')
            rows=[];names=[];unknown=[];t=tables[0]
            for raw in t['data']:
                v=dict(zip(t['fields'],raw));code=v['證券代號'].strip()
                if code not in codes:
                    if code.startswith('00'):unknown.append((code,day,v['證券名稱'].strip(),json.dumps(v,ensure_ascii=False),url))
                    continue
                prices=[to_float(v[k]) for k in ['開盤價','最高價','最低價','收盤價']]
                if all(x is not None for x in prices) and not(prices[2]<=prices[0]<=prices[1] and prices[2]<=prices[3]<=prices[1]):raise ValueError('Invalid OHLC')
                rows.append((code,'上市',day,*prices,to_int(v['成交股數']),to_int(v['成交金額']),url));names.append((code,'上市',v['證券名稱'].strip(),day,day,'官方歷史行情觀測，非掛牌起訖'))
            with c:
                c.executemany('INSERT OR REPLACE INTO ETF日頻 VALUES(?,?,?,?,?,?,?,?,?,?)',rows)
                c.executemany('INSERT OR REPLACE INTO ETF上市歷史候選 VALUES(?,?,?,?,?)',unknown)
                for r in names:c.execute('''INSERT INTO ETF歷史名稱觀測 VALUES(?,?,?,?,?,?) ON CONFLICT(代號,市場,名稱) DO UPDATE SET 首次觀測日期=MIN(首次觀測日期,excluded.首次觀測日期),末次觀測日期=MAX(末次觀測日期,excluded.末次觀測日期)''',r)
                c.execute('INSERT INTO ETF抓取紀錄 VALUES(?,?,?)',('TWSE_ETF_HISTORY',day,len(rows)))
            (ROOT/'progress.json').write_text(json.dumps({'stage':'上市歷史商品涵蓋補抓','completed_days':i,'total_days':len(days),'through':day,'end':end,'pending':['候選ETF官方分類核對','上櫃配息','分割比例公告','還原價','淨值','驗證合併發布']},ensure_ascii=False,indent=2));print(f'{i}/{len(days)} {day} ETF{len(rows)} 待分類{len(unknown)}',flush=True)
        print('上市歷史涵蓋掃描完成，待分類與其他階段仍未完成。',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',required=True);p.add_argument('--end',required=True);a=p.parse_args();run(a.base,a.end)
