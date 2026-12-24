"""Optional ETF publication metadata and fail-closed staging review gates."""
import math

from .etf_merge import REQUIRED

CORE = ('ETF涵蓋說明', 'ETF日頻', 'ETF上櫃日頻', 'ETF還原價', 'ETF還原涵蓋',
        'ETF還原未完成', 'ETF正式淨值', 'ETF折溢價')


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def review(conn):
    """Stock-only snapshots remain compatible; any ETF payload needs full review.

    Missing historical NAV may be documented in the reviewed coverage statement.
    A missing close must never become an available adjusted price. Counts cover
    every ETF table, including source evidence and explicit missingness records.
    """
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND substr(name,1,3)='ETF' ORDER BY name")]
    if not names:
        return None
    missing = set(CORE) - set(names)
    if missing:
        raise ValueError('ETF發布缺少必要表：' + ','.join(sorted(missing)))
    coverage = {k: {'status': state, 'description': text}
                for k,state,text in conn.execute('SELECT 類別,狀態,說明 FROM ETF涵蓋說明')}
    pending = [k for k in REQUIRED if coverage.get(k, {}).get('status') != '驗證完成']
    limitations = []
    if pending:
        if 'ETF發布限制' in names:
            limitations = [dict(zip(('category','description','authorization'), r)) for r in
                           conn.execute('SELECT 類別,缺漏說明,接受依據 FROM ETF發布限制')]
        accepted = {r['category'] for r in limitations if r['description'].strip() and r['authorization'].strip()}
        if not set(pending).issubset(accepted):
            raise ValueError('ETF尚未完成驗證：' + ','.join(pending))
    incomplete = list(conn.execute('SELECT 代號 FROM ETF還原未完成'))
    if incomplete:
        if not limitations or 'ETF資料缺漏' not in names:
            raise ValueError('ETF仍有還原未完成項目')
        declared = {(code, market): reason for code,market,reason in
                    conn.execute('SELECT 代號,市場,原因 FROM ETF資料缺漏') if reason.strip()}
        for code,market in conn.execute('SELECT 代號,市場 FROM ETF還原未完成'):
            if (code,market) not in declared:
                raise ValueError('ETF還原未完成缺少明示缺漏')
            if conn.execute('SELECT 1 FROM ETF還原價 WHERE 代號=? AND 市場=? AND (可用<>0 OR 還原收盤價 IS NOT NULL) LIMIT 1', (code,market)).fetchone():
                raise ValueError('ETF未知範圍不得提供可用還原價')
    counts = {}
    for name in names:
        table = quoted(name)
        counts[name] = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        keys = [r[1] for r in conn.execute(f'PRAGMA table_info({table})') if r[5]]
        if keys:
            key_sql = ','.join(map(quoted, keys))
            null_sql = ' OR '.join(quoted(k) + ' IS NULL' for k in keys)
            if conn.execute(f'SELECT COUNT(*) FROM {table} WHERE {null_sql}').fetchone()[0]:
                raise ValueError(f'{name} 主鍵有缺值')
            if conn.execute(f'SELECT COUNT(*) FROM (SELECT {key_sql} FROM {table} GROUP BY {key_sql} HAVING COUNT(*)>1)').fetchone()[0]:
                raise ValueError(f'{name} 主鍵重複')
    if not counts['ETF還原價'] or not counts['ETF正式淨值']:
        raise ValueError('ETF還原價或正式淨值為空')
    if 'ETF淨值待核實' in names:
        for table, day_col, currency_col in [('ETF正式淨值','淨值日','幣別'), ('ETF折溢價','日期','幣別')]:
            if conn.execute(f'''SELECT 1 FROM {table} v JOIN ETF淨值待核實 q
                ON v.代號=q.代號 AND v.市場=q.市場 AND v.{day_col}=q.日期
                AND v.{currency_col}=q.幣別 LIMIT 1''').fetchone():
                raise ValueError('待核實淨值不得提供正式淨值或折溢價')
    for factor, price, available in conn.execute('SELECT 累積還原因子,還原收盤價,可用 FROM ETF還原價'):
        if (factor is None or not math.isfinite(factor) or factor <= 0 or available not in (0,1)
                or (available == 1 and price is None)
                or (price is not None and (not math.isfinite(price) or price <= 0))):
            raise ValueError('ETF還原因子、價格或可用標記無效')
    # An available adjusted price must be backed by the same day's raw close.
    # Missing source prices remain unavailable, even if a factor is known.
    raw_prices = '''WITH raw AS (
        SELECT 代號,市場,日期,收盤價 FROM ETF日頻
        UNION ALL SELECT 代號,'上櫃',日期,收盤價 FROM ETF上櫃日頻
    ) SELECT a.累積還原因子,a.還原收盤價,r.收盤價
      FROM ETF還原價 a LEFT JOIN raw r
      ON a.代號=r.代號 AND a.市場=r.市場 AND a.日期=r.日期
      WHERE a.可用=1'''
    for factor, adjusted, close in conn.execute(raw_prices):
        if close is None or not math.isfinite(close) or close <= 0:
            raise ValueError('ETF可用還原價缺少當日有效原始收盤價')
        expected = factor * close
        if not math.isfinite(expected) or not math.isclose(adjusted, expected, rel_tol=1e-9, abs_tol=1e-8):
            raise ValueError('ETF還原價與原始收盤價及還原因子不符')
    for nav, currency in conn.execute('SELECT 每單位淨值,幣別 FROM ETF正式淨值'):
        if nav is None or not math.isfinite(nav) or nav <= 0 or not currency:
            raise ValueError('ETF正式淨值或幣別無效')
    nav_columns = {r[1] for r in conn.execute('PRAGMA table_info(ETF正式淨值)')}
    latest = {
        'listed_quote': conn.execute("SELECT MAX(日期) FROM ETF日頻 WHERE 市場='上市'").fetchone()[0],
        'otc_quote': conn.execute('SELECT MAX(日期) FROM ETF上櫃日頻').fetchone()[0],
        'nav_observation': conn.execute('SELECT MAX(淨值日) FROM ETF正式淨值').fetchone()[0] if '淨值日' in nav_columns else None,
    }
    return {'schema_version': 1, 'tables': counts, 'coverage': coverage,
            'latest_observed_dates': latest,
            'completeness': '已標示缺漏' if limitations else '驗證完成',
            'limitations': limitations,
            'adjusted_price_method': '向後現金及單位數調整；非配息再投資報酬率',
            'nav_publication_time': '以公告時間欄位為準；NULL表示來源未提供，取得時間不代表公告時間'}
