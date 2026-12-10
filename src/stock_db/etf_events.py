"""Import source-verified pilot events; no claim of full event coverage."""
import datetime as dt
import json
import math
from pathlib import Path


def import_verified_splits(conn, path):
    rows = json.loads(Path(path).read_text())['分割']
    verified = []
    for r in rows:
        dates = [dt.date.fromisoformat(r[k]) for k in
                 ['最後交易日', '停牌起日', '停牌迄日', '恢復交易日']]
        ratio = float(r['新單位對舊單位比例'])
        if not (dates[0] < dates[1] <= dates[2] < dates[3]):
            raise ValueError('Invalid split suspension chronology')
        if not math.isfinite(ratio) or ratio <= 0 or not r['來源'].startswith('https://'):
            raise ValueError('Invalid split ratio or missing source')
        verified.append((r['代號'], *[d.isoformat() for d in dates], ratio,
                         r['官方恢復買賣參考價'], r['來源']))
    conn.execute('''CREATE TABLE IF NOT EXISTS ETF分割(
        代號 TEXT,最後交易日 TEXT,停牌起日 TEXT,停牌迄日 TEXT,恢復交易日 TEXT,
        新單位對舊單位比例 REAL,官方恢復買賣參考價 REAL,來源 TEXT,
        PRIMARY KEY(代號,恢復交易日))''')
    conn.executemany('INSERT OR REPLACE INTO ETF分割 VALUES(?,?,?,?,?,?,?,?)', verified)
    conn.execute('''CREATE TABLE IF NOT EXISTS ETF涵蓋說明(
        類別 TEXT PRIMARY KEY,狀態 TEXT,說明 TEXT)''')
    conn.execute('INSERT OR REPLACE INTO ETF涵蓋說明 VALUES(?,?,?)',
                 ('分割事件','部分', '僅匯入已核對官方公告的事件；其他商品與完整歷史事件仍待補抓，禁止據此宣稱完整還原價。'))
    conn.commit()
    return len(verified)


def dividend_rows(data, start, end, source):
    """The official ETF distribution endpoint is the classifier, not today's registry."""
    from .parse import roc_date, to_float
    if data.get('status') != 'ok' or data.get('fields', [])[:3] != ['證券代號','證券簡稱','除息交易日']:
        raise ValueError('Unexpected ETF dividend schema')
    out = {}
    for r in data.get('data', []):
        day, amount = roc_date(r[2]), to_float(r[5])
        if not day or not start <= day <= end or amount is None:
            continue
        if amount < 0:
            raise ValueError('Negative ETF distribution')
        row=(str(r[0]).strip(),day,roc_date(r[3]),roc_date(r[4]),amount,source)
        key=row[:2]
        if key in out and out[key] != row:
            raise ValueError('Conflicting ETF distribution records')
        out[key]=row
    return list(out.values())
