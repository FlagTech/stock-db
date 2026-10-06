"""命令列：stock-db build / update / check。"""
import argparse
import datetime as dt
import sys

from . import check, company, daily, db, exright, monthly, quarterly, tradedays
from .fetch import Blocked, Fetcher
from .parse import today_taipei

STEPS = ('company', 'daily', 'quarterly', 'monthly', 'exright')
EARLIEST = dt.date(2004, 2, 11)


def _date(s):
    return dt.date.fromisoformat(s)


def build(conn, fetcher, start, end, steps):
    today = today_taipei()
    if 'company' in steps:
        company.run(conn, fetcher)
    if 'daily' in steps:
        daily.run(conn, fetcher, tradedays.trading_days(conn, fetcher, start, end))
    if 'quarterly' in steps:
        quarterly.run(conn, fetcher, [yq for yq in quarterly.ready_quarters(start.year, today)
                                      if yq[0] <= end.year])
    if 'monthly' in steps:
        monthly.run(conn, fetcher, [ym for ym in monthly.ready_months(start.year, today)
                                    if ym[0] <= end.year])
    changed = set()
    if 'exright' in steps:
        # 當年度還會有新事件，每次都重抓
        changed = exright.run(conn, fetcher, range(start.year, end.year + 1), today,
                              force={today.year})
    exright.adjust(conn, changed)
    company.update_market_cap(conn)


def update(conn, fetcher):
    today = today_taipei()
    days = tradedays.trading_days(conn, fetcher, today - dt.timedelta(days=14), today)
    for source in daily.SOURCES:
        days += db.failed_keys(conn, source)
    company.run(conn, fetcher)
    daily.run(conn, fetcher, days)
    # 最近一期重抓，收進晚申報或更正的資料；之前失敗的也一併補抓
    qs = quarterly.ready_quarters(today.year - 1, today)
    quarterly.run(conn, fetcher, sorted(set(qs[-1:] + [_parse_q(k) for k in db.failed_keys(conn, 't163sb04')])),
                  force=qs[-1:])
    ms = monthly.ready_months(today.year - 1, today)
    monthly.run(conn, fetcher, sorted(set(ms[-1:] + [_parse_m(k) for k in db.failed_keys(conn, 't21sc03')])),
                force=ms[-1:])
    years = {today.year, (today - dt.timedelta(days=31)).year}
    changed = exright.run(conn, fetcher, sorted(years), today, force=years)
    exright.adjust(conn, changed)
    company.update_market_cap(conn)


def _parse_q(k):
    y, q = k.split('-Q')
    return int(y), int(q)


def _parse_m(k):
    y, m = k.split('-')
    return int(y), int(m)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):   # 導向檔案或管線時一律輸出 UTF-8
        if stream.isatty():
            stream.reconfigure(errors='replace')
        else:
            stream.reconfigure(encoding='utf-8', errors='replace')
    p = argparse.ArgumentParser(prog='stock-db', description='以官方公開資料建立台股（上市）資料庫')
    p.add_argument('--db', default=str(db.DEFAULT_DB), help='資料庫路徑（預設 data/stock.db）')
    p.add_argument('--delay', type=float, default=3.0, help='同一網站請求間隔秒數，最少 3')
    sub = p.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build', help='首次建置／回補歷史，可中斷續抓')
    b.add_argument('--start', type=_date, default=dt.date(2013, 1, 1), help='起始日期，預設 2013-01-01')
    b.add_argument('--end', type=_date, default=None, help='結束日期，預設今天')
    b.add_argument('--only', default=','.join(STEPS),
                   help=f'只執行部分步驟，逗號分隔：{",".join(STEPS)}')
    b.add_argument('--no-check', action='store_true', help='結束後不執行資料檢查')
    u = sub.add_parser('update', help='日常更新')
    u.add_argument('--no-check', action='store_true', help='結束後不執行資料檢查')
    sub.add_parser('check', help='資料檢查')
    args = p.parse_args(argv)

    conn = db.connect(args.db)
    fetcher = Fetcher(delay=args.delay)
    try:
        if args.cmd == 'build':
            if args.start < EARLIEST:
                p.error(f'--start 不得早於 {EARLIEST}（MI_INDEX 最早日期）')
            steps = {s.strip() for s in args.only.split(',') if s.strip()}
            if steps - set(STEPS):
                p.error(f'--only 只能是 {",".join(STEPS)}')
            build(conn, fetcher, args.start, args.end or today_taipei(), steps)
        elif args.cmd == 'update':
            update(conn, fetcher)
        if args.cmd == 'check' or not args.no_check:
            check.run(conn)
    except Blocked as exc:
        print(f'\n停止執行：{exc}', file=sys.stderr)
        print('已完成的資料都已寫入，稍後再執行同一指令會從未完成處續抓。', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('\n已中斷。已完成的資料都已寫入，下次執行同一指令會從未完成處續抓。', file=sys.stderr)
        return 130
    finally:
        conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
