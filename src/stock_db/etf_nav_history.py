"""Resume official SITCA daily NAV queries, including foreign-market calendar days."""
import argparse
import datetime as dt
import fcntl
import gzip
import json
import math
import os
import sqlite3
from pathlib import Path

from lxml import html

from .etf_nav import SCHEMA
from .fetch import Fetcher

URL = 'https://www.sitca.org.tw/ROC/Industry/IN2106.aspx?pid=IN2213_02'
DATE_FIELD = 'ctl00$ContentPlaceHolder1$txtQ_Date'
HEADERS = ['類型代號', '公司代號', '公司名稱', '受益憑證代號', '基金統編',
           '基金名稱', '幣別', '淨值', '前一日淨值', '漲跌']


def form_data(text, day):
    tree = html.fromstring(text)
    data = {n.get('name'): n.get('value', '') for n in tree.xpath('//input[@type="hidden"]')}
    if '__VIEWSTATE' not in data:
        raise ValueError('SITCA query form missing')
    data.update({DATE_FIELD: day.replace('-', ''),
                 'ctl00$ContentPlaceHolder1$ddlQ_Comid': '',
                 'ctl00$ContentPlaceHolder1$BtnQuery': '查詢'})
    return data


def history_rows(text, day, markets, acquired_at):
    tree = html.fromstring(text)
    if '只能查詢近五年資料' in tree.text_content():
        raise ValueError('SITCA only permits the most recent five years')
    echoed = tree.xpath('//input[@name=$name]/@value', name=DATE_FIELD)
    if echoed != [day.replace('-', '')]:
        raise ValueError('SITCA response query date mismatch')
    tables = []
    for table in tree.xpath('//table'):
        trs = table.xpath('./tr|./tbody/tr')
        if trs and [n.text_content().strip() for n in trs[0].xpath('./td|./th')] == HEADERS:
            tables.append(trs)
    if len(tables) != 1:
        if not tables and any(message in tree.text_content()
                              for message in ('本日查無符合資料!!', '查無資料')):
            return [], []
        raise ValueError('SITCA NAV table missing or ambiguous')
    result, excluded = {}, []
    for tr in tables[0][1:]:
        cells = [n.text_content().strip() for n in tr.xpath('./td|./th')]
        if len(cells) != len(HEADERS):
            raise ValueError('SITCA NAV row schema changed')
        raw = dict(zip(HEADERS, cells)); code = raw['受益憑證代號']
        if code not in markets:
            continue
        value = raw['淨值'].replace(',', '')
        if value in ('', '--', '-', 'N/A') or '註' in value:
            excluded.append({'code': code, 'day': day, 'raw_nav': value})
            continue
        value = float(value)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'{day} {code}: invalid NAV')
        currency = raw['幣別']
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise ValueError(f'{day} {code}: invalid NAV currency')
        row = (code, markets[code], day, value, currency, None, raw['基金統編'],
               None, acquired_at, URL)
        key = (code, currency)
        if key in result and result[key] != row:
            raise ValueError(f'{day} {code}: conflicting NAV rows')
        result[key] = row
    return list(result.values()), excluded


def run(root, start, end):
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    cache = root/'nav-history-raw'; cache.mkdir(exist_ok=True)
    first, last = map(dt.date.fromisoformat, (start, end))
    if first > last:
        raise ValueError('Invalid NAV date range')
    with (root/'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        active = {'pid': os.getpid(), 'command': 'stock_db.etf_nav_history',
                  'db': str(root/'etf.db'), 'log': str(root/'nav-history.log'),
                  'status': 'running', 'started_at': dt.datetime.now(dt.timezone.utc).isoformat()}
        (root/'active-build.json').write_text(json.dumps(active, ensure_ascii=False, indent=2))
        c = sqlite3.connect(root/'etf.db'); c.execute(SCHEMA)
        c.execute('''CREATE TABLE IF NOT EXISTS ETF淨值查詢紀錄(
        日期 TEXT PRIMARY KEY,筆數 INTEGER,排除紀錄JSON TEXT,取得時間 TEXT,來源 TEXT)''')
        c.commit()
        markets = {}
        for code, market in c.execute("SELECT 代號,市場 FROM ETF基本資料 UNION SELECT 代號,市場 FROM ETF日頻 UNION SELECT 代號,'上櫃' FROM ETF上櫃日頻"):
            if code in markets and markets[code] != market:
                raise ValueError('Ambiguous ETF market: '+code)
            markets[code] = market
        done = {r[0] for r in c.execute('SELECT 日期 FROM ETF淨值查詢紀錄')}
        total = (last-first).days+1
        f = Fetcher(); page = f.get_html(URL, 'SITCA NAV query form', 'utf-8')
        for i in range(total):
            day = (first+dt.timedelta(days=i)).isoformat()
            if day in done:
                continue
            page = f.get_html(URL, 'SITCA NAV '+day, 'utf-8', method='POST', data=form_data(page, day))
            acquired = dt.datetime.now(dt.timezone.utc).isoformat()
            # Preserve source evidence even if the parser refuses the response.
            with gzip.open(cache/(day+'.html.gz'), 'wt', encoding='utf-8') as out:
                out.write(page)
            rows, excluded = history_rows(page, day, markets, acquired)
            with c:
                c.executemany('INSERT OR REPLACE INTO ETF正式淨值 VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
                c.execute('INSERT INTO ETF淨值查詢紀錄 VALUES(?,?,?,?,?)',
                          (day, len(rows), json.dumps(excluded, ensure_ascii=False), acquired, URL))
            done.add(day)
            status = {'stage': '公會近五年歷史淨值', 'completed_calendar_days': len(done),
                      'total_calendar_days': total, 'through': day, 'start': start, 'end': end,
                      'formal_nav_rows': c.execute('SELECT count(*) FROM ETF正式淨值').fetchone()[0],
                      'checked_at': acquired, 'note': '含非台股交易日，淨值有獨立營業日曆；公告時間未知；不代表2013起歷史完整'}
            (root/'nav-history-progress.json').write_text(json.dumps(status, ensure_ascii=False, indent=2))
            print(f'{len(done)}/{total} {day} {len(rows)} NAV rows', flush=True)
        c.close()


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--root', default='data/etf-build')
    p.add_argument('--start', required=True); p.add_argument('--end', required=True)
    args = p.parse_args()
    try:
        run(args.root, args.start, args.end)
    except Exception as exc:
        meta = Path(args.root)/'active-build.json'
        active = json.loads(meta.read_text()) if meta.exists() else {}
        if active.get('pid') == os.getpid():
            active.update(status='failed', error=f'{type(exc).__name__}: {exc}',
                          checked_at=dt.datetime.now(dt.timezone.utc).isoformat())
            meta.write_text(json.dumps(active, ensure_ascii=False, indent=2))
        raise
    else:
        meta = Path(args.root)/'active-build.json'; active = json.loads(meta.read_text())
        active.update(status='completed', checked_at=dt.datetime.now(dt.timezone.utc).isoformat())
        meta.write_text(json.dumps(active, ensure_ascii=False, indent=2))
