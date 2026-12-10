"""Earlier TPEx ETF quotations using official general daily quotations."""
import argparse
import fcntl
import json
import sqlite3
from pathlib import Path
from .fetch import Fetcher
from .parse import to_float,to_int
from .etf_build import ROOT


def parse(data,day,codes,url):
    if data.get('date')!=day.replace('-',''):raise ValueError('Wrong historical TPEx date')
    tables=data.get('tables',[])
    if not tables or not tables[0].get('data'):raise ValueError('Missing historical quotations')
    t=tables[0];required={'代號','名稱','開盤','最高','最低','收盤','成交股數','成交金額(元)'}
    if not required.issubset(t['fields']):raise ValueError('Unknown early TPEx fields')
    rows=[];names=[];unknown=[]
    for raw in t['data']:
        v=dict(zip(t['fields'],raw));code=v['代號'].strip()
        if code not in codes:
            if code.startswith('00'):unknown.append((code,v['名稱'].strip(),day))
            continue
        prices=[to_float(v[k]) for k in ('開盤','最高','最低','收盤')]
        if all(x is not None for x in prices) and not(prices[2]<=prices[0]<=prices[1] and prices[2]<=prices[3]<=prices[1]):raise ValueError('Invalid early ETF OHLC')
        rows.append((code,'上櫃',day,*prices,to_int(v['成交股數']),to_int(v['成交金額(元)']),url))
        names.append((code,'上櫃',v['名稱'].strip(),day,day,'官方行情觀測，非掛牌起訖'))
    return rows,names,unknown


def run(base,end='2017-03-31'):
    with (ROOT/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        c=sqlite3.connect(ROOT/'etf.db')
        c.execute('CREATE TABLE IF NOT EXISTS ETF待分類觀測(代號 TEXT,名稱 TEXT,日期 TEXT,PRIMARY KEY(代號,日期))')
        codes={r[0] for r in c.execute("SELECT 代號 FROM ETF基本資料 WHERE 市場='上櫃' UNION SELECT 代號 FROM ETF上櫃日頻")}
        # Official TPEx archive explicitly identifies this retired bond ETF.
        codes.add('006202')
        with c:c.execute('INSERT OR REPLACE INTO ETF涵蓋說明 VALUES(?,?,?)',('歷史006202分類','官方確認','https://www.tpex.org.tw/storage/eb_data/9912/0500151.htm；歷史債券型ETF，非推測代號分類'))
        with sqlite3.connect(Path(base).resolve().as_uri()+'?mode=ro',uri=True) as b:
            days=[r[0] for r in b.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ? ORDER BY 日期',('2013-01-01',end))]
        done={r[0] for r in c.execute("SELECT 日期 FROM ETF抓取紀錄 WHERE 來源='TPEX_EARLY'")};f=Fetcher()
        for i,day in enumerate(days,1):
            if day in done:continue
            url='https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date='+day.replace('-','/')+'&response=json'
            d=f.get_json(url,'早期上櫃ETF '+day);rows,names,unknown=parse(d,day,codes,url)
            with c:
                c.executemany('INSERT OR REPLACE INTO ETF日頻 VALUES(?,?,?,?,?,?,?,?,?,?)',rows)
                for r in names:
                    c.execute('''INSERT INTO ETF歷史名稱觀測 VALUES(?,?,?,?,?,?) ON CONFLICT(代號,市場,名稱) DO UPDATE SET 首次觀測日期=MIN(首次觀測日期,excluded.首次觀測日期),末次觀測日期=MAX(末次觀測日期,excluded.末次觀測日期)''',r)
                c.executemany('INSERT OR REPLACE INTO ETF待分類觀測 VALUES(?,?,?)',unknown)
                c.execute('INSERT INTO ETF抓取紀錄 VALUES(?,?,?)',('TPEX_EARLY',day,len(rows)))
            p={'stage':'上櫃早期行情','completed_days':i,'total_days':len(days),'through':day,'end':end,'listed_completed_days':3397,'tpex_recent_completed_days':2358,'pending':['上市下市商品歷史行情','完整事件與還原價','淨值涵蓋','驗證合併發布']}
            (ROOT/'progress.json').write_text(json.dumps(p,ensure_ascii=False,indent=2));print(f'{i}/{len(days)} {day} {len(rows)}筆 候選{len(unknown)}',flush=True)
        print('早期行情階段完成，其他階段仍待處理。',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',required=True);a=p.parse_args();run(a.base)
