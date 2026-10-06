"""季頻：公開資訊觀測站綜合損益表彙總（t163sb04），累計數換算成單季。"""
import datetime as dt
import io
import re

import pandas as pd

from . import db
from .parse import clean_code, is_stock, to_float, to_int

URL = 'https://mopsov.twse.com.tw/mops/web/ajax_t163sb04'
FIELDS = ['營業收入', '營業毛利', '營業費用', '營業利益', '稅前淨利', '本期淨利', '母公司淨利', '每股盈餘']
# 各產業格式（一般業、銀行、證券、保險、金控、其他）的欄位名稱，依序找第一個存在的。
CANDIDATES = {
    '營業收入': ['營業收入', '收益', '淨收益', '收入'],
    '營業毛利': ['營業毛利（毛損）淨額', '營業毛利（毛損）'],
    '營業費用': ['營業費用'],
    '營業利益': ['營業利益（損失）', '營業利益'],
    '稅前淨利': ['稅前淨利（淨損）', '繼續營業單位稅前淨利（淨損）', '繼續營業單位稅前損益', '繼續營業單位稅前純益（純損）'],
    '本期淨利': ['本期淨利（淨損）', '本期稅後淨利（淨損）'],
    '母公司淨利': ['淨利（淨損）歸屬於母公司業主', '淨利（損）歸屬於母公司業主'],
    '每股盈餘': ['基本每股盈餘（元）'],
}
# 找不到上列欄位時改用兩欄相加：銀行業沒有營業收入合計，以「利息淨收益＋利息以外淨損益」計
SUMS = {'營業收入': ('利息淨收益', '利息以外淨損益')}


def deadline(year, q) -> dt.date:
    """財報公告截止日（一般公司）。"""
    return {1: dt.date(year, 5, 15), 2: dt.date(year, 8, 14),
            3: dt.date(year, 11, 14), 4: dt.date(year + 1, 3, 31)}[q]


def ready_quarters(start_year, today):
    return [(y, q) for y in range(start_year, today.year + 1) for q in range(1, 5)
            if today > deadline(y, q)]


def key(year, q):
    return f'{year}-Q{q}'


def _norm(name):
    if isinstance(name, tuple):
        name = name[-1]
    return re.sub(r'\s', '', str(name)).replace('(', '（').replace(')', '）')


def parse(html, year, q):
    """回傳累計數列（每股一列）；找不到任何損益表時回傳 None。"""
    try:
        tables = pd.read_html(io.StringIO(html))
    except ValueError:
        return None
    rows, found = {}, False
    for t in tables:
        cols = [_norm(c) for c in t.columns]
        if '公司代號' not in cols:
            continue
        found = True
        idx = {}
        for i, c in enumerate(cols):
            idx.setdefault(c, i)
        pick = {f: next((idx[c] for c in CANDIDATES[f] if c in idx), None) for f in FIELDS}
        for vals in t.itertuples(index=False):
            code = clean_code(vals[idx['公司代號']])
            if not is_stock(code):
                continue
            row = {'股號': code, '年度': year, '季度': q}
            for f, i in pick.items():
                conv = to_float if f == '每股盈餘' else to_int
                if i is not None:
                    row[f] = conv(vals[i])
                elif f in SUMS and all(c in idx for c in SUMS[f]):
                    parts = [conv(vals[idx[c]]) for c in SUMS[f]]
                    row[f] = None if None in parts else sum(parts)
                else:
                    row[f] = None
            rows[code] = row
    return list(rows.values()) if found else None


def rebuild_single(conn, code_years):
    """由累計數重算單季：Q1 = 累計 Q1，Qn = 累計 Qn − 累計 Qn-1；缺前一季時存 NULL。"""
    cols = ', '.join(FIELDS)
    out = []
    for code, year in code_years:
        cum = {r[0]: dict(zip(FIELDS, r[1:])) for r in conn.execute(
            f'SELECT 季度, {cols} FROM 季頻累計 WHERE 股號 = ? AND 年度 = ?', (code, year))}
        for q, cur in cum.items():
            prev = cum.get(q - 1) if q > 1 else {f: 0 for f in FIELDS}
            row = {'股號': code, '年度': year, '季度': q}
            for f in FIELDS:
                a, b = cur[f], (prev or {}).get(f)
                v = None if a is None or b is None else a - b
                row[f] = round(v, 2) if f == '每股盈餘' and v is not None else v
            out.append(row)
    db.upsert(conn, '季頻', out, ('股號', '年度', '季度'))


def fetch(conn, fetcher, year, q):
    form = {'encodeURIComponent': 1, 'step': 1, 'firstin': 1, 'off': 1, 'isQuery': 'Y',
            'TYPEK': 'sii', 'year': str(year - 1911), 'season': f'{q:02d}'}
    label = f't163sb04 {key(year, q)}'
    html = fetcher.get_html(URL, label, 'utf-8', method='POST', data=form)
    if html is None:
        return '失敗', 0, f'{label}：HTTP 404'
    if 'ajax_t51sb13' in html:   # 2013 年以前為 IFRS 前格式，網站轉到另一個查詢頁，不支援
        return '無資料', 0, 'IFRS 實施前（2012 年以前）的財報格式不支援'
    rows = parse(html, year, q)
    if rows is None:
        if '查無' in html or '無資料' in html:
            return '無資料', 0, '查無資料'
        return '失敗', 0, f'{label}：找不到綜合損益表，回傳格式可能改變'
    if not rows:
        return '無資料', 0, '表格沒有普通股'
    db.upsert(conn, '季頻累計', rows, ('股號', '年度', '季度'))
    rebuild_single(conn, {(r['股號'], year) for r in rows})
    return '成功', len(rows), None


def run(conn, fetcher, quarters, force=()):
    st = db.statuses(conn, 't163sb04')
    todo = [yq for yq in quarters if st.get(key(*yq)) not in db.FINISHED or yq in force]
    print(f'季頻：需要抓取 {len(todo)} 季', flush=True)
    for i, (y, q) in enumerate(todo, 1):
        db.run(conn, 't163sb04', key(y, q), lambda: fetch(conn, fetcher, y, q), f'[{i}/{len(todo)}] ')
