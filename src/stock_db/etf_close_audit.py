"""Retain official evidence for ETF close-null rows with reported activity."""
import datetime as dt
import fcntl
import json
import os
import sqlite3
from pathlib import Path

from .fetch import Fetcher
from .parse import to_float

ROOT = Path('data/etf-build')


def listed_evidence(data, day, codes, source):
    if data.get('date') != day.replace('-', '') or data.get('stat') != 'OK':
        raise ValueError('Wrong listed quote response date or status')
    tables = [t for t in data.get('tables', []) if '每日收盤行情' in (t.get('title') or '')]
    if len(tables) != 1:
        raise ValueError('Missing listed quote table')
    table, found = tables[0], {}
    for raw in table['data']:
        row = dict(zip(table['fields'], raw))
        code = row['證券代號'].strip()
        if code not in codes:
            continue
        if code in found:
            raise ValueError('Duplicate security in source response')
        close = row['收盤價']
        state = '原始來源未提供收盤價' if to_float(close) is None else '來源現提供收盤價，待核對更新'
        found[code] = (code, '上市', day, state, str(close), json.dumps(row, ensure_ascii=False), source)
    if set(found) != set(codes):
        raise ValueError('Missing security in source response')
    return list(found.values())


def run():
    with (ROOT / 'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = dict(pid=os.getpid(), command='stock_db.etf_close_audit', db=str(ROOT / 'etf.db'),
                     log=str(ROOT / 'close-audit.log'), status='running',
                     started_at=dt.datetime.now(dt.timezone.utc).isoformat())
        active = ROOT / 'active-build.json'
        active.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        try:
            c = sqlite3.connect(ROOT / 'etf.db')
            c.execute('''CREATE TABLE IF NOT EXISTS ETF價格缺值說明(
                代號 TEXT,市場 TEXT,日期 TEXT,狀態 TEXT,原始收盤值 TEXT,原始成交資訊JSON TEXT,來源 TEXT,
                PRIMARY KEY(代號,市場,日期))''')
            targets = c.execute('''SELECT 代號,日期 FROM ETF日頻 WHERE 市場='上市'
                AND 收盤價 IS NULL AND 成交單位數>0 ORDER BY 日期,代號''').fetchall()
            by_day = {}
            for code, day in targets:
                by_day.setdefault(day, set()).add(code)
            fetcher = Fetcher()
            for i, (day, codes) in enumerate(by_day.items(), 1):
                existing = {r[0] for r in c.execute(
                    "SELECT 代號 FROM ETF價格缺值說明 WHERE 市場='上市' AND 日期=?", (day,))}
                if codes <= existing:
                    continue
                url = 'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=' + day.replace('-', '') + '&type=ALLBUT0999&response=json'
                cache = ROOT / ('null-close-listed-' + day.replace('-', '') + '.json')
                data = json.loads(cache.read_text()) if cache.exists() else fetcher.get_json(url, 'ETF原始收盤價核對 ' + day)
                rows = listed_evidence(data, day, codes, url)
                cache.write_text(json.dumps(data, ensure_ascii=False))
                with c:
                    c.executemany('INSERT OR REPLACE INTO ETF價格缺值說明 VALUES(?,?,?,?,?,?,?)', rows)
                (ROOT / 'close-audit-progress.json').write_text(json.dumps(dict(
                    stage='上市原始收盤價缺值核對', completed_dates=i, total_dates=len(by_day),
                    through=day, total_target_rows=len(targets)), ensure_ascii=False, indent=2))
                print(f'{i}/{len(by_day)} {day} 核對{len(rows)}筆', flush=True)
            state['status'] = 'completed'
        except Exception as exc:
            state.update(status='stopped', error=str(exc))
            raise
        finally:
            state['checked_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
            active.write_text(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
