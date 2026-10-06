"""交易日：證交所 FMTQIK（每日市場成交資訊）每月列出當月所有交易日，含早年的週六補班交易日。"""
import datetime as dt

from . import db
from .parse import now_taipei, roc_date

URL = 'https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={y}{m:02d}01&response=json'


def _months(start, end):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _month_end(y, m):
    return (dt.date(y + 1, 1, 1) if m == 12 else dt.date(y, m + 1, 1)) - dt.timedelta(days=1)


def fetch(conn, fetcher, y, m):
    data = fetcher.get_json(URL.format(y=y, m=m), f'FMTQIK {y}-{m:02d}')
    if not isinstance(data, dict) or data.get('stat') != 'OK':
        return '失敗', 0, f'交易日清單尚不可用：{data.get("stat") if isinstance(data, dict) else data}'
    days = [roc_date(r[0]) for r in data.get('data') or []]
    if not days:
        return '失敗', 0, '交易日清單為空，下次重試'
    conn.executemany('INSERT OR IGNORE INTO 交易日 VALUES (?)', [(d,) for d in days])
    return '成功', len(days), None


def trading_days(conn, fetcher, start: dt.date, end: dt.date):
    """回傳期間內的交易日。已結束的月份抓過就不再抓；當月每次重抓，且不記為成功。"""
    now = now_taipei()
    st = db.statuses(conn, 'FMTQIK')
    for y, m in _months(start, end):
        key = f'{y}-{m:02d}'
        complete = _month_end(y, m) < now.date()
        if complete and st.get(key) == '成功':
            continue
        def fetch_month():
            status, n, msg = fetch(conn, fetcher, y, m)
            # 清單與狀態一起提交，避免月底中斷後把不完整月份當作完成。
            if not complete and status == '成功':
                status, msg = '待更新', '月份尚未結束，下次重新查詢'
            return status, n, msg
        db.run(conn, 'FMTQIK', key, fetch_month)
    days = [d for (d,) in conn.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ? ORDER BY 日期',
                                       (start.isoformat(), end.isoformat()))]
    if (now.hour, now.minute) < (14, 30):   # 今天的收盤資料 14:30 後才出表
        days = [d for d in days if d != now.date().isoformat()]
    return days
