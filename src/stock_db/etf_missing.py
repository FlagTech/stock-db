"""Represent unknown distribution coverage without inventing cash events."""
from datetime import date


SCHEMA = '''CREATE TABLE IF NOT EXISTS ETF配息資料狀態(
    代號 TEXT,市場 TEXT,起日 TEXT,迄日 TEXT,
    狀態 TEXT NOT NULL CHECK(狀態='未知'),
    每單位配息 REAL CHECK(每單位配息 IS NULL),
    原因 TEXT NOT NULL,檢查時間 TEXT NOT NULL,
    PRIMARY KEY(代號,市場,起日,迄日))'''


def record_unknown(conn, code, market, start, end, reason, checked_at):
    """A range-level NULL is not a zero payout or a fabricated ex-date.

    Existing official cash events and raw prices remain unchanged. This status
    does not authorize adjusted prices or imply verified absence of payouts.
    """
    if date.fromisoformat(start) > date.fromisoformat(end) or not reason.strip():
        raise ValueError('配息未知範圍或原因無效')
    conn.execute(SCHEMA)
    conn.execute('INSERT OR REPLACE INTO ETF配息資料狀態 VALUES(?,?,?,?,?,NULL,?,?)',
                 (code, market, start, end, '未知', reason, checked_at))
