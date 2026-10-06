"""月營收：公開資訊觀測站 t21sc03（Big5 HTML，依產業分成多張表）。"""
import datetime as dt
import io
import re

import pandas as pd

from . import db
from .parse import clean_code, is_stock, text, to_float, to_int

COLUMNS = {   # 表頭最後一層（去空白）→ 欄位
    '當月營收': ('營業收入', to_int),
    '上月營收': ('上月營收', to_int),
    '去年當月營收': ('去年同月營收', to_int),
    '上月比較增減(%)': ('月增率', to_float),
    '去年同月增減(%)': ('年增率', to_float),
    '當月累計營收': ('累計營收', to_int),
    '去年累計營收': ('去年累計營收', to_int),
    '前期比較增減(%)': ('累計年增率', to_float),
    '備註': ('備註', text),
}


def url(year, month, suffix=True):
    return (f'https://mopsov.twse.com.tw/nas/t21/sii/t21sc03_{year - 1911}_{month}'
            f'{"_0" if suffix else ""}.html')


def ready_months(start_year, today):
    """每月 10 日為申報截止日，11 日起才抓上個月。"""
    out = []
    for y in range(start_year, today.year + 1):
        for m in range(1, 13):
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            if today >= dt.date(ny, nm, 11):
                out.append((y, m))
    return out


def key(year, month):
    return f'{year}-{month:02d}'


def _norm(name):
    if isinstance(name, tuple):
        name = name[-1]
    return re.sub(r'\s', '', str(name)).replace('（', '(').replace('）', ')')


def parse(html, year, month):
    try:
        tables = pd.read_html(io.StringIO(html))
    except ValueError:
        return None
    rows, found = {}, False
    for t in tables:
        cols = [_norm(c) for c in t.columns]
        if '公司代號' not in cols or '當月營收' not in cols:
            continue
        found = True
        idx = {c: cols.index(c) for c in COLUMNS if c in cols}
        code_i = cols.index('公司代號')
        for vals in t.itertuples(index=False):
            code = clean_code(vals[code_i])
            if not is_stock(code):
                continue
            row = {'股號': code, '年度': year, '月份': month}
            for c, (field, conv) in COLUMNS.items():
                row[field] = conv(vals[idx[c]]) if c in idx else None
            rows[code] = row
    return list(rows.values()) if found else None


def fetch(conn, fetcher, year, month):
    label = f't21sc03 {key(year, month)}'
    html = fetcher.get_html(url(year, month), label, 'cp950')
    if html is None:   # 較早年份的檔名沒有 _0
        html = fetcher.get_html(url(year, month, False), label, 'cp950')
    if html is None:
        return '無資料', 0, 'HTTP 404'
    rows = parse(html, year, month)
    if rows is None:
        return '失敗', 0, f'{label}：找不到月營收表格，回傳格式可能不同'
    if not rows:
        return '無資料', 0, '表格沒有普通股'
    db.upsert(conn, '月營收', rows, ('股號', '年度', '月份'))
    return '成功', len(rows), None


def run(conn, fetcher, months, force=()):
    st = db.statuses(conn, 't21sc03')
    todo = [ym for ym in months if st.get(key(*ym)) not in db.FINISHED or ym in force]
    print(f'月營收：需要抓取 {len(todo)} 個月', flush=True)
    for i, (y, m) in enumerate(todo, 1):
        db.run(conn, 't21sc03', key(y, m), lambda: fetch(conn, fetcher, y, m), f'[{i}/{len(todo)}] ')
