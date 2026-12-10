"""TPEx ETF historical quotations, retaining published volume/value units."""
import argparse
import fcntl
import json
import sqlite3
from pathlib import Path
from .fetch import Fetcher
from .parse import to_float,to_int

ROOT=Path('data/etf-build')


def parse(data, day, url):
    if data.get('date') != day.replace('-',''):
        raise ValueError('TPEx response date mismatch')
    tables=data.get('tables',[])
    if len(tables)!=1 or not tables[0].get('data'):
        raise ValueError('Missing TPEx ETF quotation data')
    t=tables[0];fields=t['fields']
    volume=next((k for k in ('成交張數','成交仟股') if k in fields),None)
    if not volume or '成交仟元' not in fields:
        raise ValueError('Unknown TPEx units')
    rows=[]
    for raw in t['data']:
        v=dict(zip(fields,raw));prices=[to_float(v[k]) for k in ('開盤','最高','最低','收盤')]
        if all(x is not None for x in prices) and not(prices[2]<=prices[0]<=prices[1] and prices[2]<=prices[3]<=prices[1]):
            raise ValueError('Invalid TPEx OHLC')
        rows.append((v['證券代號'].strip(),v['證券名稱'].strip(),day,*prices,
                     to_float(v[volume]),volume,to_float(v['成交仟元']),'成交仟元',to_int(v['筆數']),url))
    return rows


def run(base,end):
    with (ROOT/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        c=sqlite3.connect(ROOT/'etf.db')
        c.execute('''CREATE TABLE IF NOT EXISTS ETF上櫃日頻(
          代號 TEXT,名稱 TEXT,日期 TEXT,開盤價 REAL,最高價 REAL,最低價 REAL,收盤價 REAL,
          成交量原值 REAL,成交量單位 TEXT,成交金額原值 REAL,成交金額單位 TEXT,成交筆數 INTEGER,來源 TEXT,
          PRIMARY KEY(代號,日期))''')
        c.execute('''CREATE TABLE IF NOT EXISTS ETF行情原始回應(來源 TEXT,日期 TEXT,回應JSON TEXT,PRIMARY KEY(來源,日期))''')
        with sqlite3.connect(Path(base).resolve().as_uri()+'?mode=ro',uri=True) as b:
            days=[r[0] for r in b.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ? ORDER BY 日期',('2017-04-01',end))]
        done={r[0] for r in c.execute("SELECT 日期 FROM ETF抓取紀錄 WHERE 來源='TPEX_ETF_HISTORICAL'")}
        f=Fetcher()
        for i,day in enumerate(days,1):
            if day in done:continue
            url='https://www.tpex.org.tw/www/zh-tw/ETFReport/historical?type=Daily&cate=all&date='+day.replace('-','/')+'&response=json'
            d=f.get_json(url,'上櫃ETF '+day);rows=parse(d,day,url)
            with c:
                c.executemany('INSERT OR REPLACE INTO ETF上櫃日頻 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',rows)
                c.execute('INSERT OR REPLACE INTO ETF行情原始回應 VALUES(?,?,?)',('TPEX_ETF_HISTORICAL',day,json.dumps(d,ensure_ascii=False)))
                c.execute('INSERT INTO ETF抓取紀錄 VALUES(?,?,?)',('TPEX_ETF_HISTORICAL',day,len(rows)))
            p={'stage':'上櫃歷史行情','completed_days':i,'total_days':len(days),'through':day,'end':end,
               'listed_completed_days':c.execute("SELECT COUNT(DISTINCT 日期) FROM ETF抓取紀錄 WHERE 來源 IN ('TWSE_MI_INDEX','TWSE_ETF_HISTORY') AND 日期<=?",(end,)).fetchone()[0],'coverage_floor':'2017-04-01','notes':'早於2017/04的行情需另驗證其他官方來源；原始成交單位保留',
               'pending':['上櫃2017年前歷史來源','已下市ETF與名稱歷史','完整分割事件','還原價','淨值與折溢價','驗證合併發布']}
            (ROOT/'progress.json').write_text(json.dumps(p,ensure_ascii=False,indent=2));print(f'{i}/{len(days)} {day} {len(rows)}筆',flush=True)
        print('上櫃2017/04以後行情階段完成，其他階段待處理。',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--base',required=True);p.add_argument('--end',required=True);a=p.parse_args();run(a.base,a.end)
