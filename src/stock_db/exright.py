"""除權息（TWT49U）、股本變動（減資 TWTAUU、變更面額 TWTB8U）與還原收盤價（向後調整）。"""
from . import db
from .parse import clean_code, is_stock, roc_date, text, to_float

BASE = 'https://www.twse.com.tw/rwd/zh/{path}?startDate={start}&endDate={end}&response=json'


def _exright_row(r, f):
    return {'除權息前收盤價': to_float(r[f['除權息前收盤價']]),
            '除權息參考價': to_float(r[f['除權息參考價']]),
            '權值息值': to_float(r[f['權值+息值']]),
            '類型': text(r[f['權/息']])}


def _reduction_row(r, f):
    return {'停止買賣前收盤價': to_float(r[f['停止買賣前收盤價格']]),
            '恢復買賣參考價': to_float(r[f['恢復買賣參考價']]),
            '類型': '減資', '原因': text(r[f['減資原因']])}


def _par_row(r, f):
    return {'停止買賣前收盤價': to_float(r[f['停止買賣前收盤價格']]),
            '恢復買賣參考價': to_float(r[f['恢復買賣參考價']]),
            '類型': '變更面額', '原因': None}


# 來源 → (網址路徑, 寫入的表, 日期欄, 列轉換, 用來判斷有無變動的兩欄)
SOURCES = {
    'TWT49U': ('exRight/TWT49U', '除權息', '資料日期', _exright_row, ('除權息前收盤價', '除權息參考價')),
    'TWTAUU': ('reducation/TWTAUU', '股本變動', '恢復買賣日期', _reduction_row, ('停止買賣前收盤價', '恢復買賣參考價')),
    'TWTB8U': ('change/TWTB8U', '股本變動', '恢復買賣日期', _par_row, ('停止買賣前收盤價', '恢復買賣參考價')),
}


def _norm(name):
    return str(name).strip().replace(' ', '')


def fetch(conn, fetcher, source, year, today, changed: set):
    """抓一整年的事件；新增或數值有變的股號加入 changed，之後重算還原價。"""
    path, table, date_field, convert, cmp = SOURCES[source]
    end = min(f'{year}1231', today.strftime('%Y%m%d'))
    data = fetcher.get_json(BASE.format(path=path, start=f'{year}0101', end=end), f'{source} {year}')
    if not isinstance(data, dict) or data.get('stat') != 'OK':
        return '無資料', 0, data.get('stat') if isinstance(data, dict) else None
    tables = data.get('tables') or [data]
    t = next((t for t in tables if isinstance(t, dict) and t.get('fields') and t.get('data')), None)
    if t is None:
        return '無資料', 0, '沒有資料表'
    f = {_norm(n): i for i, n in enumerate(t['fields'])}
    rows = []
    for r in t['data']:
        code = clean_code(r[f['股票代號']])
        day = roc_date(r[f[date_field]])
        if is_stock(code) and day <= today.isoformat():   # 已公告但尚未生效的事件先不收
            rows.append({'股號': code, '日期': day, **convert(r, f)})
    old = {(c, d): (a, b) for c, d, a, b in conn.execute(
        f'SELECT 股號, 日期, {cmp[0]}, {cmp[1]} FROM {table} WHERE 日期 LIKE ?', (f'{year}-%',))}
    invalidated = set()
    for r in rows:
        if old.get((r['股號'], r['日期'])) != (r[cmp[0]], r[cmp[1]]):
            invalidated.add(r['股號'])
    db.upsert(conn, table, rows, ('股號', '日期'))
    # 與事件同一交易提交：即使提交後中斷，NULL 也會讓下次 adjust 補算。
    conn.executemany('UPDATE 日頻 SET 還原收盤價 = NULL WHERE 股號 = ?',
                     [(code,) for code in invalidated])
    changed.update(invalidated)
    return '成功', len(rows), None


def run(conn, fetcher, years, today, force=()):
    """依年抓三個來源，回傳有新事件的股號。"""
    changed = set()
    for source in SOURCES:
        st = db.statuses(conn, source)
        for y in years:
            if st.get(str(y)) in db.FINISHED and y not in force:
                continue
            db.run(conn, source, str(y), lambda: fetch(conn, fetcher, source, y, today, changed))
    return changed


def _factors(conn, code):
    """全部調整事件（日期新到舊）：因子＝參考價 ÷ 事件前收盤價。"""
    rows = conn.execute('''
        SELECT 日期, 除權息參考價, 除權息前收盤價 FROM 除權息 WHERE 股號 = ?
        UNION ALL
        SELECT 日期, 恢復買賣參考價, 停止買賣前收盤價 FROM 股本變動 WHERE 股號 = ?
        ORDER BY 日期 DESC''', (code, code))
    return [(d, ref / prev) for d, ref, prev in rows if ref and prev]


def adjust(conn, full_codes=()):
    """計算還原收盤價。

    向後調整：最新一天等於收盤價；事件日之前的價格乘上累積因子（除權息、減資、變更面額）。
    full_codes 重算全部歷史（有新事件時）；其他股票只補上還原收盤價為 NULL 的日期。
    """
    full = set(full_codes)
    partial = {c for (c,) in conn.execute(
        'SELECT DISTINCT 股號 FROM 日頻 WHERE 收盤價 IS NOT NULL AND 還原收盤價 IS NULL')} - full
    for codes, only_null in ((full, False), (partial, True)):
        for code in sorted(codes):
            events = _factors(conn, code)
            sql = 'SELECT 日期, 收盤價 FROM 日頻 WHERE 股號 = ?'
            if only_null:
                sql += ' AND 還原收盤價 IS NULL'
            updates, factor, k = [], 1.0, 0
            for day, close in conn.execute(sql + ' ORDER BY 日期 DESC', (code,)).fetchall():
                while k < len(events) and events[k][0] > day:
                    factor *= events[k][1]
                    k += 1
                updates.append((None if close is None else round(close * factor, 4), code, day))
            conn.executemany('UPDATE 日頻 SET 還原收盤價 = ? WHERE 股號 = ? AND 日期 = ?', updates)
    conn.commit()
    print(f'還原收盤價：全部重算 {len(full)} 檔，補算 {len(partial)} 檔', flush=True)
