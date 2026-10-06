"""SQLite 連線、upsert 與抓取紀錄。"""
import sqlite3
from pathlib import Path

from .fetch import Blocked, FetchError
from .parse import now_taipei

DEFAULT_DB = Path('data/stock.db')
FINISHED = ('成功', '無資料')


def connect(path=DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript((Path(__file__).with_name('schema.sql')).read_text('utf-8'))
    return conn


def _q(name):
    return f'"{name}"'


def upsert(conn, table, rows, keys):
    """以主鍵 upsert；只更新 rows 裡有的欄位，其他欄位保留原值。"""
    if not rows:
        return
    cols = list(rows[0])
    updates = [c for c in cols if c not in keys]
    sql = (f'INSERT INTO {_q(table)} ({", ".join(map(_q, cols))}) '
           f'VALUES ({", ".join("?" * len(cols))}) '
           f'ON CONFLICT ({", ".join(map(_q, keys))}) DO ')
    sql += ('UPDATE SET ' + ', '.join(f'{_q(c)} = excluded.{_q(c)}' for c in updates)
            if updates else 'NOTHING')
    conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])


def log(conn, source, key, status, n=None, msg=None):
    conn.execute('INSERT OR REPLACE INTO 抓取紀錄 VALUES (?, ?, ?, ?, ?, ?)',
                 (source, key, status, n, msg, now_taipei().strftime('%Y-%m-%d %H:%M:%S')))
    conn.commit()


def statuses(conn, source) -> dict:
    return dict(conn.execute('SELECT 日期, 狀態 FROM 抓取紀錄 WHERE 來源 = ?', (source,)))


def failed_keys(conn, source) -> list:
    return [k for (k,) in conn.execute(
        "SELECT 日期 FROM 抓取紀錄 WHERE 來源 = ? AND 狀態 = '失敗' ORDER BY 日期", (source,))]


def run(conn, source, key, fn, prefix=''):
    """執行一個抓取項目並寫入抓取紀錄，回傳狀態。

    fn 寫入資料（不 commit）並回傳 (狀態, 筆數, 訊息)；資料與紀錄在同一次 commit 寫入。
    Blocked 會記錄後往上拋，讓整個程式停止。
    """
    try:
        status, n, msg = fn()
    except Blocked as exc:
        conn.rollback()
        log(conn, source, key, '失敗', None, str(exc))
        raise
    except FetchError as exc:
        conn.rollback()
        status, n, msg = '失敗', None, str(exc)
    except Exception as exc:   # 解析錯誤等：記錄下來繼續下一項
        conn.rollback()
        status, n, msg = '失敗', None, f'{source} {key}：處理資料時發生錯誤 {type(exc).__name__}: {exc}'
    log(conn, source, key, status, n, msg)
    line = f'{prefix}{source} {key}：{status}'
    if n:
        line += f' {n} 筆'
    if msg and status != '無資料':
        line += f'（{msg}）'
    print(line, flush=True)
    return status
