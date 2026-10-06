"""日頻：證交所 MI_INDEX、BWIBBU_d、T86、MI_MARGN 四個端點，同一天合併成一列。"""
import datetime as dt
import re

from . import db
from .parse import clean_code, is_stock, now_taipei, to_float, to_int

SOURCES = {
    'MI_INDEX': ('afterTrading/MI_INDEX', 'type=ALLBUT0999'),
    'BWIBBU_d': ('afterTrading/BWIBBU_d', 'selectType=ALL'),
    'T86': ('fund/T86', 'selectType=ALLBUT0999'),
    'MI_MARGN': ('marginTrading/MI_MARGN', 'selectType=ALL'),
}
RECENT_DAYS = 3   # 這幾天內查無資料視為「尚未出表」，記為失敗以便下次補抓


def _norm(name):
    return re.sub(r'\s', '', str(name)).replace('（', '(').replace('）', ')')


def _tables(data):
    tables = data.get('tables')
    if tables:
        return [t for t in tables if isinstance(t, dict) and t.get('fields')]
    return [data] if data.get('fields') else []


def _pick(data, keyword, code_fields):
    """依標題關鍵字找表；找不到時改找含股號欄位、列數最多的表。"""
    tables = _tables(data)
    for t in tables:
        if keyword in (t.get('title') or '') and t.get('data'):
            return t
    cands = [t for t in tables
             if t.get('data') and code_fields & {_norm(f) for f in t['fields']}]
    return max(cands, key=lambda t: len(t['data'])) if cands else None


def _positions(fields):
    pos = {}
    for i, f in enumerate(fields):
        pos.setdefault(_norm(f), []).append(i)
    return pos


def _iter(table, code_fields):
    pos = _positions(table['fields'])
    code_i = next(pos[c][0] for c in code_fields if c in pos)
    for r in table['data']:
        code = clean_code(r[code_i])
        if is_stock(code):
            yield code, r, pos


def _cell(r, pos, name, conv, n=0):
    idx = pos.get(name)
    return conv(r[idx[n]]) if idx and len(idx) > n else None


def _sum(*vals):
    return None if any(v is None for v in vals) else sum(vals)


def parse_mi_index(data, day):
    t = _pick(data, '每日收盤行情', {'證券代號'})
    if t is None:
        return None
    return [{
        '股號': code, '日期': day,
        '開盤價': _cell(r, p, '開盤價', to_float),
        '最高價': _cell(r, p, '最高價', to_float),
        '最低價': _cell(r, p, '最低價', to_float),
        '收盤價': _cell(r, p, '收盤價', to_float),
        '成交股數': _cell(r, p, '成交股數', to_int),
        '成交金額': _cell(r, p, '成交金額', to_int),
    } for code, r, p in _iter(t, {'證券代號'})]


def parse_bwibbu(data, day):
    t = _pick(data, '本益比', {'證券代號'})
    if t is None:
        return None
    return [{
        '股號': code, '日期': day,
        '殖利率': _cell(r, p, '殖利率(%)', to_float),
        '本益比': _cell(r, p, '本益比', to_float),
        '股價淨值比': _cell(r, p, '股價淨值比', to_float),
        '_收盤價': _cell(r, p, '收盤價', to_float),
    } for code, r, p in _iter(t, {'證券代號'})]


def parse_t86(data, day):
    t = _pick(data, '三大法人', {'證券代號'})
    if t is None:
        return None
    rows = []
    for code, r, p in _iter(t, {'證券代號'}):
        def g(name):
            return _cell(r, p, name, to_int)
        # 欄位名稱隨年份不同：近年外資拆成「不含外資自營商」與「外資自營商」
        if '外陸資買賣超股數(不含外資自營商)' in p:
            foreign = g('外陸資買賣超股數(不含外資自營商)')
            if '外資自營商買賣超股數' in p:
                foreign = _sum(foreign, g('外資自營商買賣超股數'))
        else:
            foreign = g('外資買賣超股數')
        if '自營商買賣超股數' in p:
            dealer = g('自營商買賣超股數')
        elif '自營商買賣超股數(自行買賣)' in p and '自營商買賣超股數(避險)' in p:
            dealer = _sum(g('自營商買賣超股數(自行買賣)'), g('自營商買賣超股數(避險)'))
        else:
            dealer = None
        rows.append({'股號': code, '日期': day, '外資買賣超': foreign,
                     '投信買賣超': g('投信買賣超股數'), '自營商買賣超': dealer,
                     '三大法人買賣超': g('三大法人買賣超股數')})
    return rows


def parse_mi_margn(data, day):
    codes = {'代號', '股票代號'}
    t = _pick(data, '融資融券彙總', codes)
    if t is None:
        return None
    # 融資、融券欄位同名（買進、賣出、今日餘額各出現兩次），第一次是融資、第二次是融券
    return [{
        '股號': code, '日期': day,
        '融資買進': _cell(r, p, '買進', to_int, 0),
        '融資賣出': _cell(r, p, '賣出', to_int, 0),
        '融資餘額': _cell(r, p, '今日餘額', to_int, 0),
        '融券賣出': _cell(r, p, '賣出', to_int, 1),
        '融券買進': _cell(r, p, '買進', to_int, 1),
        '融券餘額': _cell(r, p, '今日餘額', to_int, 1),
    } for code, r, p in _iter(t, codes)]


PARSERS = {'MI_INDEX': parse_mi_index, 'BWIBBU_d': parse_bwibbu,
           'T86': parse_t86, 'MI_MARGN': parse_mi_margn}


def _compare_close(conn, rows, day):
    """BWIBBU_d 與 MI_INDEX 的收盤價應一致；不一致寫進抓取紀錄訊息，供 check 列出。"""
    mi = dict(conn.execute('SELECT 股號, 收盤價 FROM 日頻 WHERE 日期 = ? AND 收盤價 IS NOT NULL', (day,)))
    bad = [f'{r["股號"]}({mi[r["股號"]]:g}≠{r["_收盤價"]:g})' for r in rows
           if r['_收盤價'] is not None and r['股號'] in mi and abs(mi[r['股號']] - r['_收盤價']) > 1e-6]
    for r in rows:
        del r['_收盤價']
    if bad:
        return f'收盤價與 MI_INDEX 不一致 {len(bad)} 筆：' + '、'.join(bad[:10])
    return None


def fetch(conn, fetcher, source, day, recent):
    path, query = SOURCES[source]
    url = (f'https://www.twse.com.tw/rwd/zh/{path}?date={day.replace("-", "")}'
           f'&{query}&response=json')
    data = fetcher.get_json(url, f'{source} {day}')
    if not isinstance(data, dict) or data.get('stat') != 'OK':
        stat = data.get('stat') if isinstance(data, dict) else None
        if recent:
            return '失敗', 0, f'{source} {day}：尚無資料（{stat}），可能尚未出表，下次自動補抓'
        return '無資料', 0, stat
    rows = PARSERS[source](data, day)
    if rows is None:
        return '失敗', 0, f'{source} {day}：找不到資料表，回傳格式可能改變'
    if not rows:
        return '無資料', 0, '資料表沒有普通股'
    msg = _compare_close(conn, rows, day) if source == 'BWIBBU_d' else None
    db.upsert(conn, '日頻', rows, ('股號', '日期'))
    return '成功', len(rows), msg


def run(conn, fetcher, days):
    """days 為交易日（見 tradedays）。"""
    days = sorted(set(days))
    st = {s: db.statuses(conn, s) for s in SOURCES}
    todo = [d for d in days if any(st[s].get(d) not in db.FINISHED for s in SOURCES)]
    print(f'日頻：候選 {len(days)} 天，需要抓取 {len(todo)} 天', flush=True)
    today = now_taipei().date()
    for i, day in enumerate(todo, 1):
        recent = (today - dt.date.fromisoformat(day)).days <= RECENT_DAYS
        prefix = f'[{i}/{len(todo)}] '
        mi = st['MI_INDEX'].get(day)
        if mi not in db.FINISHED:
            mi = db.run(conn, 'MI_INDEX', day,
                        lambda: fetch(conn, fetcher, 'MI_INDEX', day, recent), prefix)
        if mi == '失敗':
            continue   # 行情都沒有（多半是尚未出表），其他端點下次一起補
        for source in list(SOURCES)[1:]:
            if st[source].get(day) in db.FINISHED:
                continue
            db.run(conn, source, day,
                   lambda s=source: fetch(conn, fetcher, s, day, recent), prefix)
