"""資料檢查（CLAUDE.md 第七節）。只讀取資料庫，不發出網路請求。"""
import statistics

KEYS = {'公司': ('股號',), '日頻': ('股號', '日期'), '季頻': ('股號', '年度', '季度'),
        '季頻累計': ('股號', '年度', '季度'), '月營收': ('股號', '年度', '月份'),
        '除權息': ('股號', '日期'), '股本變動': ('股號', '日期')}
DAILY_COUNTS = {'MI_INDEX': '成交股數', 'BWIBBU_d': '股價淨值比', 'T86': '三大法人買賣超', 'MI_MARGN': '融資餘額'}


def _section(title):
    print(f'\n== {title} ==')


def run(conn) -> int:
    problems = 0

    def bad(msg):
        nonlocal problems
        problems += 1
        print('  ✗', msg)

    _section('主鍵、日期、股號格式')
    for table, keys in KEYS.items():
        cols = ', '.join(keys)
        dup = conn.execute(f'SELECT COUNT(*) FROM (SELECT {cols} FROM {table} '
                           f'GROUP BY {cols} HAVING COUNT(*) > 1)').fetchone()[0]
        if dup:
            bad(f'{table}：主鍵重複 {dup} 組')
        if '日期' in keys:
            n = conn.execute(f'SELECT COUNT(*) FROM {table} WHERE 日期 IS NULL').fetchone()[0]
            if n:
                bad(f'{table}：日期為 NULL {n} 筆')
        n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE NOT (股號 GLOB '[1-9][0-9][0-9][0-9]')"
                         ).fetchone()[0]
        if n:
            bad(f'{table}：股號格式不正確 {n} 筆')
        total = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        print(f'  {table}：{total:,} 筆')

    _section('日頻收盤價 vs BWIBBU_d 收盤價')
    rows = conn.execute("SELECT 日期, 訊息 FROM 抓取紀錄 WHERE 來源 = 'BWIBBU_d' "
                        "AND 訊息 LIKE '收盤價%不一致%' ORDER BY 日期").fetchall()
    for day, msg in rows[:20]:
        bad(f'{day} {msg}')
    if not rows:
        print('  一致')

    _section('每日股票數量突然減少（少於前 20 個交易日中位數的 85%）')
    cols = ', '.join(f'COUNT({c})' for c in DAILY_COUNTS.values())
    days = conn.execute(f'SELECT 日期, {cols} FROM 日頻 GROUP BY 日期 ORDER BY 日期').fetchall()
    found = 0
    for j, source in enumerate(DAILY_COUNTS):
        hist = []
        for row in days:
            n = row[j + 1]
            if len(hist) >= 5:
                med = statistics.median(hist[-20:])
                if med and n < med * 0.85:
                    found += 1
                    if found <= 30:
                        bad(f'{row[0]} {source}：{n} 檔（近期中位數 {med:.0f}）')
            if n:
                hist.append(n)
    if found > 30:
        print(f'  …共 {found} 筆')
    if not found:
        print('  沒有異常')

    _section('季頻：四季單季營收加總 = 全年累計')
    rows = conn.execute('''
        SELECT s.股號, s.年度, SUM(s.營業收入), c.營業收入 FROM 季頻 s
        JOIN 季頻累計 c ON c.股號 = s.股號 AND c.年度 = s.年度 AND c.季度 = 4
        GROUP BY s.股號, s.年度 HAVING COUNT(s.營業收入) = 4 AND SUM(s.營業收入) != c.營業收入
    ''').fetchall()
    for code, year, total, annual in rows[:20]:
        bad(f'{code} {year}：單季合計 {total:,} ≠ 全年 {annual:,}')
    if not rows:
        print('  一致')

    _section('月營收：12 個月加總 vs 財報全年營收（差異超過 5%）')
    rows = conn.execute('''
        SELECT m.股號, m.年度, SUM(m.營業收入) AS 月合計, c.營業收入 AS 全年 FROM 月營收 m
        JOIN 季頻累計 c ON c.股號 = m.股號 AND c.年度 = m.年度 AND c.季度 = 4
        GROUP BY m.股號, m.年度 HAVING COUNT(m.營業收入) = 12 AND 全年 > 0
            AND ABS(月合計 - 全年) > 全年 * 0.05
        ORDER BY ABS(月合計 - 全年) * 1.0 / 全年 DESC
    ''').fetchall()
    n_pairs = conn.execute('''
        SELECT COUNT(*) FROM (SELECT 1 FROM 月營收 m JOIN 季頻累計 c
        ON c.股號 = m.股號 AND c.年度 = m.年度 AND c.季度 = 4
        GROUP BY m.股號, m.年度 HAVING COUNT(m.營業收入) = 12)''').fetchone()[0]
    print(f'  可比對 {n_pairs} 組，差異超過 5% 的 {len(rows)} 組'
          '（金融業與合併／個體口徑不同時差異屬正常，以下列出最大的 10 組供人工判斷）')
    for code, year, total, annual in rows[:10]:
        print(f'  · {code} {year}：月合計 {total:,} vs 全年 {annual:,}（{total / annual - 1:+.1%}）')

    _section('台積電 2330 抽查（請與證交所、公開資訊觀測站網頁核對）')
    for title, sql in [
        ('日頻最近 5 天', 'SELECT 日期, 收盤價, 還原收盤價, 成交股數, 本益比, 外資買賣超, 融資餘額 '
                       "FROM 日頻 WHERE 股號 = '2330' ORDER BY 日期 DESC LIMIT 5"),
        ('季頻最近 4 季', 'SELECT 年度, 季度, 營業收入, 母公司淨利, 每股盈餘 FROM 季頻 '
                       "WHERE 股號 = '2330' ORDER BY 年度 DESC, 季度 DESC LIMIT 4"),
        ('月營收最近 3 個月', 'SELECT 年度, 月份, 營業收入, 年增率, 累計營收 FROM 月營收 '
                         "WHERE 股號 = '2330' ORDER BY 年度 DESC, 月份 DESC LIMIT 3"),
        ('公司', "SELECT 股名, 產業別, 已發行股數, 市值, 資料日期 FROM 公司 WHERE 股號 = '2330'"),
    ]:
        print(f'  {title}：')
        for r in conn.execute(sql):
            print('   ', r)

    _section('抓取紀錄中仍為「失敗」的項目')
    rows = conn.execute("SELECT 來源, 日期, 訊息 FROM 抓取紀錄 WHERE 狀態 = '失敗' "
                        'ORDER BY 來源, 日期').fetchall()
    for source, day, msg in rows[:50]:
        bad(f'{source} {day}：{msg}')
    if len(rows) > 50:
        print(f'  …共 {len(rows)} 筆')
    if not rows:
        print('  沒有')

    print(f'\n檢查完成：{problems} 項需要注意')
    return problems
