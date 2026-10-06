"""公司：證交所 OpenAPI t187ap03_L，產業別中文名稱來自 ISIN 清單。"""
import io

import pandas as pd

from . import db
from .parse import clean_code, is_stock, roc_date, text, to_int, today_taipei

OPENAPI = 'https://openapi.twse.com.tw/v1/opendata/t187ap03_L'
ISIN = 'https://isin.twse.com.tw/isin/C_public.jsp?strMode=2'


def industries(html):
    """ISIN 清單第一欄是「2330　台積電」，第五欄是產業別。"""
    df = pd.read_html(io.StringIO(html))[0]
    out = {}
    for vals in df.itertuples(index=False):
        code = clean_code(str(vals[0]).split('　')[0])
        if is_stock(code):
            out[code] = text(vals[4])
    return out


def fetch(conn, fetcher):
    data = fetcher.get_json(OPENAPI, '公司 t187ap03_L')
    html = fetcher.get_html(ISIN, '公司 ISIN 清單', 'cp950')
    ind = industries(html) if html else {}
    rows = []
    for d in data:
        code = clean_code(d.get('公司代號'))
        if not is_stock(code):
            continue
        rows.append({'股號': code, '股名': text(d.get('公司簡稱')),
                     '公司名稱': text(d.get('公司名稱')), '市場別': '上市',
                     '產業別': ind.get(code), '上市日期': roc_date(d.get('上市日期')),
                     '實收資本額': to_int(d.get('實收資本額')),
                     '已發行股數': to_int(d.get('已發行普通股數或TDR原股發行股數')),
                     '資料日期': roc_date(d.get('出表日期'))})
    if not rows:
        return '失敗', 0, '公司 t187ap03_L：沒有任何普通股資料'
    db.upsert(conn, '公司', rows, ('股號',))
    missing = sum(r['產業別'] is None for r in rows)
    return '成功', len(rows), f'{missing} 家在 ISIN 清單找不到產業別' if missing else None


def run(conn, fetcher):
    key = today_taipei().isoformat()
    return db.run(conn, '公司', key, lambda: fetch(conn, fetcher))


def update_market_cap(conn):
    conn.execute('''
        UPDATE 公司 SET 市值 = CAST(ROUND(已發行股數 * (
            SELECT 收盤價 FROM 日頻 d
            WHERE d.股號 = 公司.股號 AND d.收盤價 IS NOT NULL
            ORDER BY d.日期 DESC LIMIT 1)) AS INTEGER)''')
    conn.commit()
    print('公司：已更新市值', flush=True)
