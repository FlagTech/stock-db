"""Resumable ETF staging harvest. Never publishes or changes the stock database."""
import argparse
import datetime as dt
import fcntl
import io
import json
import sqlite3
from pathlib import Path

import pandas as pd

from .fetch import Fetcher
from .parse import roc_date, to_float, to_int

ROOT = Path('data/etf-build')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS ETF基本資料(代號 TEXT,市場 TEXT,名稱 TEXT,掛牌日期 TEXT,來源 TEXT,PRIMARY KEY(代號,市場));
CREATE TABLE IF NOT EXISTS ETF日頻(代號 TEXT,市場 TEXT,日期 TEXT,開盤價 REAL,最高價 REAL,最低價 REAL,收盤價 REAL,成交單位數 INTEGER,成交金額 INTEGER,來源 TEXT,PRIMARY KEY(代號,市場,日期));
CREATE TABLE IF NOT EXISTS ETF配息(代號 TEXT,除息日 TEXT,基準日 TEXT,發放日 TEXT,每單位配息 REAL,來源 TEXT,PRIMARY KEY(代號,除息日));
CREATE TABLE IF NOT EXISTS ETF抓取紀錄(來源 TEXT,日期 TEXT,筆數 INTEGER,PRIMARY KEY(來源,日期));
'''


def registry(html, market, url):
    active = False
    result = []
    for r in pd.read_html(io.StringIO(html))[0].itertuples(index=False, name=None):
        if len(set(map(str, r))) == 1:
            active = str(r[0]).strip() == 'ETF'
            continue
        if active:
            parts = str(r[0]).split(maxsplit=1)
            if len(parts) == 2:
                result.append((parts[0], market, parts[1], roc_date(r[2]), url))
    if not result:
        raise ValueError(f'{market} ETF registry empty; refusing to continue')
    return result


def run(base, end):
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/'build.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        c = sqlite3.connect(ROOT/'etf.db')
        c.executescript(SCHEMA)
        f = Fetcher()
        for market, mode in [('上市', 2), ('上櫃', 4)]:
            url = f'https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}'
            html = f.get_html(url, f'{market}ETF名單', 'cp950')
            (ROOT/f'isin-{mode}.html').write_text(html)
            rows = registry(html, market, url)
            c.executemany('INSERT OR REPLACE INTO ETF基本資料 VALUES(?,?,?,?,?)', rows)
            c.commit()
            print(market, 'ETF名單', len(rows), flush=True)
        url = 'https://www.twse.com.tw/rwd/zh/ETF/etfDiv?startDate=2013&endDate='+end[:4]+'&response=json'
        data = f.get_json(url, 'ETF歷史配息')
        (ROOT/'dividends.json').write_text(json.dumps(data, ensure_ascii=False))
        from .etf_events import dividend_rows
        c.executemany('INSERT OR REPLACE INTO ETF配息 VALUES(?,?,?,?,?,?)',
                      dividend_rows(data, '2013-01-01', end, url))
        c.commit()
        # Stored stock trading calendar gives expected sessions, never infer weekdays.
        b = sqlite3.connect(Path(base).resolve().as_uri()+'?mode=ro', uri=True)
        days = [r[0] for r in b.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ? ORDER BY 日期', ('2013-01-01', end))]
        b.close()
        if not days:
            raise ValueError('Missing official baseline trading calendar')
        names = {r[0] for r in c.execute("SELECT 代號 FROM ETF基本資料 WHERE 市場='上市'")}
        done = {r[0] for r in c.execute("SELECT 日期 FROM ETF抓取紀錄 WHERE 來源='TWSE_MI_INDEX'")}
        for i, day in enumerate(days, 1):
            if day in done:
                continue
            url = 'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date='+day.replace('-', '')+'&type=ALLBUT0999&response=json'
            d = f.get_json(url, 'ETF行情 '+day)
            if d.get('stat') != 'OK' or d.get('date') != day.replace('-', ''):
                raise ValueError(f'{day}: missing or wrong-date response')
            tables = [t for t in d.get('tables', []) if '每日收盤行情' in (t.get('title') or '')]
            if len(tables) != 1:
                raise ValueError(f'{day}: missing/ambiguous quotation table')
            t = tables[0]
            n = 0
            for row in t['data']:
                v = dict(zip(t['fields'], row)); code = str(v['證券代號']).strip()
                if code not in names:
                    continue
                values = [to_float(v[k]) for k in ['開盤價', '最高價', '最低價', '收盤價']]
                if all(x is not None for x in values) and not (values[2] <= values[0] <= values[1] and values[2] <= values[3] <= values[1]):
                    raise ValueError(f'{day} {code}: invalid OHLC')
                c.execute('INSERT OR REPLACE INTO ETF日頻 VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (code, '上市', day, *values, to_int(v['成交股數']), to_int(v['成交金額']), url)); n += 1
            if not n:
                raise ValueError(f'{day}: zero ETF rows')
            c.execute('INSERT INTO ETF抓取紀錄 VALUES(?,?,?)', ('TWSE_MI_INDEX', day, n)); c.commit()
            status = {'stage':'上市歷史行情', 'completed_days':i, 'total_days':len(days), 'through':day,
                      'end':end, 'db':str(ROOT/'etf.db'), 'pending':['上櫃歷史行情','已下市ETF歷史名單','完整分割事件','還原價','淨值與折溢價','驗證合併與發布']}
            (ROOT/'progress.json').write_text(json.dumps(status, ensure_ascii=False, indent=2))
            print(f'{i}/{len(days)} {day} {n}筆', flush=True)
        print('上市行情階段完成；其他階段仍待處理，不自動宣稱全部完成。', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--base', required=True); p.add_argument('--end', required=True)
    a = p.parse_args(); run(a.base, a.end)
