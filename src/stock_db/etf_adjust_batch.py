"""Verify bounded ETF windows before making their adjusted prices available."""
import argparse
import datetime as dt
import fcntl
import json
import math
import os
import sqlite3
from collections import Counter
from pathlib import Path

from .etf_adjust import backward_prices
from .parse import roc_date, to_float


def revoke_failed_window(c, code, market, start, end):
    """Revoke intersecting coverage, including windows capped at delisting."""
    c.execute('UPDATE ETF還原價 SET 可用=0 WHERE 代號=? AND 市場=? AND 日期 BETWEEN ? AND ?',
              (code,market,start,end))
    c.execute('UPDATE ETF還原涵蓋 SET 狀態=? WHERE 代號=? AND 市場=? AND 起日<=? AND 迄日>=?',
              ('重新驗證未通過',code,market,end,start))


def verified_listing_date(current, notices):
    dates=set()
    for day,source in notices:
        dt.date.fromisoformat(day)
        if not source:raise ValueError('初次掛牌日期缺少官方依據')
        dates.add(day)
    if len(dates)>1 or (current and dates and current not in dates):
        raise ValueError('初次掛牌日期官方來源不一致')
    return current or (next(iter(dates)) if dates else None)


def verified_price_cash(code, refs, payouts, resolutions):
    """Use independently evidenced ex-date TWD cash only for price adjustment.

    Later payment-date FX amounts stay unchanged in the source payout table.
    Both notices must describe the same HKD distribution and match the two
    existing official records; absence of a distribution never proves zero cash.
    """
    result = list(payouts)
    reference = {d: cash for d, basis, cash in refs}
    seen = set()
    for day, ex_cash, paid_cash, hkd, before_source, after_source, evidence in resolutions:
        if day in seen or any(not math.isfinite(x) or x <= 0 for x in (ex_cash, paid_cash, hkd)):
            raise ValueError('配息換匯口徑重複或金額無效')
        seen.add(day)
        proof = json.loads(evidence)
        notices = [proof.get('reference_notice', {}), proof.get('payment_notice', {})]
        for notice, source, cash in zip(notices, (before_source, after_source), (ex_cash, paid_cash)):
            if (notice.get('code') != code or notice.get('event_date') != day
                    or notice.get('currency') != 'HKD' or notice.get('cash_hkd') != hkd
                    or notice.get('cash_twd') != cash or notice.get('source') != source
                    or not source.startswith('https://www.twse.com.tw/zh/ETFortune/announcement?')
                    or len(notice.get('raw_sha256', '')) != 64):
                raise ValueError('配息換匯口徑缺少相符雙份官方公告')
        if not (notices[0]['date'] < day < notices[1]['date']) or before_source == after_source:
            raise ValueError('配息換匯公告先後日期不符')
        matches = [i for i, (d, amount) in enumerate(result) if d == day and amount == paid_cash]
        if reference.get(day) != ex_cash or len(matches) != 1:
            raise ValueError('配息換匯口徑與原始金額不符')
        result[matches[0]] = (day, ex_cash)
    return result


def verified_window_end(end, quotes, calendar, terminations):
    """Bound history only by an explicit official termination and last session."""
    if not terminations:
        return end, None
    if len(terminations) != 1:
        raise ValueError('終止掛牌邊界不唯一')
    effective,last,source = terminations[0]
    if not effective or not last or not source:
        raise ValueError('終止掛牌公告未完整明示最後交易日')
    dt.date.fromisoformat(effective)
    dt.date.fromisoformat(last)
    if not source or last >= effective or last not in calendar:
        raise ValueError('終止掛牌邊界依據無效')
    if any(last < d < effective for d in calendar):
        raise ValueError('最後交易日至終止日之間尚有交易日')
    if any(d > last for d,v in quotes):
        raise ValueError('終止掛牌後仍有行情，須人工核對')
    return min(end,last), {'effective_date':effective,'last_trading_day':last,'source':source,
                          'after_termination':'不適用，不推算在台行情'}


def verified_cash_dates(cash_refs, payouts, resolutions, calendar):
    """Apply individually evidenced ex-date corrections to copies, never raw rows.

    resolutions: (original day, effective day, cash, primary source, evidence).
    Do not derive dates from the calendar alone or silently combine events.
    """
    refs = list(cash_refs)
    paid = list(payouts)
    seen = set()
    for original, effective, amount, source, evidence in resolutions:
        dt.date.fromisoformat(original)
        dt.date.fromisoformat(effective)
        if original in seen or original == effective or not source or not evidence:
            raise ValueError('除息日期核實依據無效或重複')
        seen.add(original)
        if effective not in calendar or original in calendar:
            raise ValueError('除息日期核實與交易日不符')
        r = [x for x in refs if x[0] == original]
        p = [x for x in paid if x[0] == original]
        if (len(r) != 1 or len(p) != 1 or
                not math.isclose(r[0][2], amount, abs_tol=1e-6) or
                not math.isclose(p[0][1], amount, abs_tol=1e-6) or
                any(x[0] == effective for x in refs + paid)):
            raise ValueError('除息日期核實金額/事件不符或日期衝突')
        refs = [(effective if d == original else d, b, a) for d,b,a in refs]
        paid = [(effective if d == original else d, a) for d,a in paid]
    return refs, paid


def verify_window(quotes, calendar, listing_date, start, end, cash_refs, payouts, splits):
    """Require exact calendar coverage, source agreement and cash price bases.

    cash_refs: (day, official previous price, cash); payouts: (day, cash).
    splits: (last trade, halt start, halt end, resume date, new/old ratio).
    Missing observed closes remain NULL; they are never estimated.
    """
    dt.date.fromisoformat(listing_date)
    lower = max(start, listing_date)
    expected = {d for d in calendar if lower <= d <= end}
    if not expected:
        raise ValueError('掛牌前，無區間交易日')
    quotes = [(d,v) for d,v in quotes if lower <= d <= end]
    prices = dict(quotes)
    if len(prices) != len(quotes):
        raise ValueError('行情日期重複')
    suspended = {d for d in expected for x in splits if x[1] <= d <= x[2]}
    if set(prices) != expected-suspended:
        raise ValueError('掛牌至區間末日行情涵蓋不完整或停牌尚未結束')
    cash_refs = [x for x in cash_refs if lower <= x[0] <= end]
    payouts = [x for x in payouts if lower <= x[0] <= end]
    cash = {d:a for d,b,a in cash_refs}
    announced = dict(payouts)
    if len(cash) != len(cash_refs) or len(announced) != len(payouts):
        raise ValueError('配息事件日期重複')
    if cash.keys() != announced.keys() or any(abs(a-announced[d])>1e-6 for d,a in cash.items()):
        raise ValueError('配息來源不一致或缺少事件依據')
    days = sorted(prices)
    positions = {d:i for i,d in enumerate(days)}
    bases = {}
    missing_close_bases = []
    for day,basis,amount in cash_refs:
        if not math.isfinite(basis) or basis <= 0:
            raise ValueError('官方現金事件計算基礎無效')
        if day not in prices:
            raise ValueError('配息日無行情')
        index = positions[day]
        if index and prices[days[index-1]] is not None and not math.isclose(prices[days[index-1]],basis,rel_tol=0,abs_tol=1e-6):
            raise ValueError('現金事件前收盤與官方計算基礎不一致')
        bases[day] = basis
        if index and prices[days[index-1]] is None:
            missing_close_bases.append({'event_date':day,'previous_quote_date':days[index-1],
                                        'official_basis':basis,'cash':amount,'quoted_close':None})
    effective = [(x[3],x[4]) for x in splits if lower <= x[3] <= end]
    series = backward_prices(quotes, sorted(cash.items()), effective, event_coverage_verified=True,official_cash_bases=bases)
    factors = {d:f for d,f,v in series}
    for day,amount in cash.items():
        index=positions[day]
        if index:
            prev=days[index-1]
            if not math.isclose(factors[prev]/factors[day],(bases[day]-amount)/bases[day],rel_tol=1e-12):
                raise ValueError('配息邊界因子不一致')
    for day,ratio in effective:
        index=positions[day]
        if index and not math.isclose(factors[days[index-1]]/factors[day],1/ratio,rel_tol=1e-12):
            raise ValueError('分割邊界因子不一致')
    if series[-1][1] != 1 or any(not math.isfinite(f) or f<=0 or (v is not None and (not math.isfinite(v) or v<=0)) for d,f,v in series):
        raise ValueError('還原因子或價格無效')
    return series, {'calendar_days':len(expected),'suspension_days':len(suspended),
                    'cash_events':len(cash),'split_events':len(effective),
                    'official_cash_bases_with_null_closes':missing_close_bases,
                    'null_closes_preserved':sum(v is None for d,f,v in series)}


def verify_split_inventory(data, known):
    """Require every report event to match saved evidence, regardless of count."""
    inventory = {}
    for row in data['data']:
        key = (str(row[1]).strip(), roc_date(row[0]))
        price = to_float(row[5])
        if key in inventory or price is None or not math.isfinite(price) or price <= 0:
            raise ValueError('分割參考價報表重複或價格無效')
        inventory[key] = price
    verified = {(code, day): price for code, day, price in known}
    if not inventory or len(verified) != len(known) or inventory != verified:
        raise ValueError('分割參考價報表與已核實事件不一致')


def _run_locked(db_path, base, root, end):
    root=Path(root); now=lambda:dt.datetime.now(dt.timezone.utc).isoformat()
    with (root/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        active={'pid':os.getpid(),'command':'stock_db.etf_adjust_batch','db':str(db_path),
                'log':str(root/'adjust-batch.log'),'status':'running','started_at':now()}
        (root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))
        c=sqlite3.connect(db_path)
        # The reports are complete range responses, not today's preview tables.
        twse=json.loads((root/'twse-split-history-2013-2026.json').read_text())
        data=twse['response']
        assert data['stat']=='OK' and data['startDate']=='20130101' and data['endDate']==end.replace('-','')
        known=list(c.execute('SELECT 代號,恢復交易日,官方恢復買賣參考價 FROM ETF分割'))
        verify_split_inventory(data, known)
        assert '自110年6月30日起實施' in (root/'twse-split-mechanism-20210630.txt').read_text()
        assert '11000607991' in (root/'tpex-etf-regulation-announcements.html').read_text()
        for name in ['tpex-split-results.json','tpex-reverse-results.json']:
            response=json.loads((root/name).read_text())['response']
            assert response['stat']=='ok' and response['date']=='20210601~'+end.replace('-','')
            assert len(response['tables'])==1 and response['tables'][0]['totalCount']==len(response['tables'][0]['data'])==0
        assert len(json.loads((root/'tpex-ex-calculation-fetch-audit.json').read_text())['years'])==14
        for y in range(2013,int(end[:4])+1):
            assert json.loads((root/f'twt49u-crosscheck-{y}.json').read_text())['stat']=='OK'
        b=sqlite3.connect(Path(base).resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
        calendar={x[0] for x in b.execute('SELECT 日期 FROM 交易日 WHERE 日期 BETWEEN ? AND ?',('2013-01-01',end))};b.close()
        registry={(k,m):day for k,m,day in c.execute('SELECT 代號,市場,掛牌日期 FROM ETF基本資料')}
        ipo_notices={}
        for k,m,day,source in c.execute('SELECT 代號,市場,生效日,來源 FROM ETF掛牌異動 WHERE 異動別 IN (?,?)',('初次上市','初次上櫃')):
            ipo_notices.setdefault((k,m),[]).append((day,source))
        quoted=set(c.execute('SELECT DISTINCT 代號,市場 FROM ETF日頻'))|{(k,'上櫃') for k, in c.execute('SELECT DISTINCT 代號 FROM ETF上櫃日頻')}
        c.executescript('''CREATE TABLE IF NOT EXISTS ETF還原價(代號 TEXT,市場 TEXT,日期 TEXT,累積還原因子 REAL,還原收盤價 REAL,可用 INTEGER NOT NULL CHECK(可用 IN (0,1)),PRIMARY KEY(代號,市場,日期));
        CREATE TABLE IF NOT EXISTS ETF還原涵蓋(代號 TEXT,市場 TEXT,起日 TEXT,迄日 TEXT,狀態 TEXT,配息事件數 INTEGER,分割事件數 INTEGER,驗證證據 TEXT,PRIMARY KEY(代號,市場,起日,迄日));
        CREATE TABLE IF NOT EXISTS ETF還原未完成(代號 TEXT,市場 TEXT,原因 TEXT,檢查時間 TEXT,PRIMARY KEY(代號,市場));
        CREATE TABLE IF NOT EXISTS ETF除息日期核實(代號 TEXT,市場 TEXT,原始日期 TEXT,實際除息日 TEXT,每單位配息 REAL,來源 TEXT NOT NULL,驗證證據 TEXT NOT NULL,PRIMARY KEY(代號,市場,原始日期));''')
        passed,skipped=[],[]
        for code,market in sorted(quoted):
            try:
                listing_date=verified_listing_date(registry.get((code,market)),ipo_notices.get((code,market),[]))
                if listing_date is None:
                    raise ValueError('歷史商品掛牌/下市及存續邊界尚未完整核實')
                if code.endswith(('K','C')):
                    raise ValueError('外幣加掛歷史幣別與配息口徑仍待核實')
                quotes=list(c.execute('SELECT 日期,收盤價 FROM ETF日頻 WHERE 代號=? AND 市場=? ORDER BY 日期',(code,market)))
                if market=='上櫃':
                    quotes+=list(c.execute('SELECT 日期,收盤價 FROM ETF上櫃日頻 WHERE 代號=? ORDER BY 日期',(code,)))
                    refs=list(c.execute('SELECT 日期,除息前參考價格,現金股利 FROM ETF上櫃除息參考價 WHERE 代號=? ORDER BY 日期',(code,)))
                    payouts=list(c.execute('SELECT 除息日,每單位配息 FROM ETF上櫃配息 WHERE 代號=?',(code,)))
                    payouts+=list(c.execute('SELECT 除息日,每單位配息 FROM ETF配息補充事件 WHERE 代號=? AND 市場=?',(code,market)))
                else:
                    refs=list(c.execute('SELECT 日期,除息前參考價格,權值息值 FROM ETF除息參考價 WHERE 代號=? ORDER BY 日期',(code,)))
                    payouts=list(c.execute('SELECT 除息日,每單位配息 FROM ETF配息 WHERE 代號=?',(code,)))
                resolutions=list(c.execute('SELECT 原始日期,實際除息日,每單位配息,來源,驗證證據 FROM ETF除息日期核實 WHERE 代號=? AND 市場=?',(code,market)))
                refs,payouts=verified_cash_dates(refs,payouts,resolutions,calendar)
                currency_resolutions = []
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ETF配息口徑核實'").fetchone():
                    currency_resolutions = list(c.execute('SELECT 除息日,除息口徑台幣,發放口徑台幣,港幣配息,事前公告來源,發放公告來源,驗證證據 FROM ETF配息口徑核實 WHERE 代號=? AND 市場=?', (code,market)))
                    payouts = verified_price_cash(code, refs, payouts, currency_resolutions)
                splits=list(c.execute('SELECT 最後交易日,停牌起日,停牌迄日,恢復交易日,新單位對舊單位比例 FROM ETF分割 WHERE 代號=?',(code,)))
                terminations=list(c.execute('SELECT 生效日,最後交易日,來源 FROM ETF掛牌異動 WHERE 代號=? AND 市場=? AND 異動別 IN (?,?)',(code,market,'終止上市','終止上櫃')))
                window_end,termination=verified_window_end(end,quotes,calendar,terminations)
                series,proof=verify_window(quotes,calendar,listing_date,'2013-01-01',window_end,refs,payouts,splits)
                proof.update({'checked_at':now(),'official_ipo':listing_date,'ipo_notices':ipo_notices.get((code,market),[]),'split_report':twse['source'],'verified_cash_date_resolutions':resolutions,
                              'verified_price_cash_resolutions':currency_resolutions,
                              'cash_reference_table':'ETF上櫃除息參考價' if market=='上櫃' else 'ETF除息參考價',
                              'window_end':window_end,'termination':termination,
                              'scope':'僅明示日期區間；非所有ETF完成','method':'向後現金及單位數調整；非配息再投資報酬率'})
                with c:
                    c.executemany('INSERT OR REPLACE INTO ETF還原價 VALUES(?,?,?,?,?,?)',[(code,market,d,f,v,int(v is not None)) for d,f,v in series])
                    c.execute('INSERT OR REPLACE INTO ETF還原涵蓋 VALUES(?,?,?,?,?,?,?,?)',(code,market,'2013-01-01',window_end,'區間驗證完成',proof['cash_events'],proof['split_events'],json.dumps(proof,ensure_ascii=False)))
                    c.execute('DELETE FROM ETF還原未完成 WHERE 代號=? AND 市場=?',(code,market))
                passed.append({'code':code,'market':market,'rows':len(series),**proof})
            except ValueError as error:
                with c:
                    c.execute('INSERT OR REPLACE INTO ETF還原未完成 VALUES(?,?,?,?)',(code,market,str(error),now()))
                    revoke_failed_window(c,code,market,'2013-01-01',end)
                skipped.append({'code':code,'market':market,'reason':str(error)})
        audit={'checked_at':now(),'through':end,'quoted_codes':len(quoted),'verified_codes':len(passed),
               'new_or_reverified_rows':sum(x['rows'] for x in passed),'unavailable_null_rows':sum(x['null_closes_preserved'] for x in passed),
               'passed':passed,'skipped':skipped,'skip_reasons':dict(Counter(x['reason'] for x in skipped)),
               'quick_check':c.execute('PRAGMA quick_check').fetchone()[0],'all_etfs_complete':False}
        (root/'adjust-batch-audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2))
        active.update(status='completed',checked_at=now());(root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))
        print(json.dumps({k:v for k,v in audit.items() if k not in ('passed','skipped')},ensure_ascii=False),flush=True)


def run(db_path, base, root, end):
    try:
        return _run_locked(db_path, base, root, end)
    except Exception as exc:
        # Preflight failures must not leave a dead worker marked as running.
        # Reacquire the lock and check ownership before touching shared metadata.
        try:
            with (Path(root)/'build.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                meta = Path(root)/'active-build.json'
                active = json.loads(meta.read_text())
                if active.get('pid') == os.getpid() and active.get('status') == 'running':
                    active.update(status='failed', error=f'{type(exc).__name__}: {exc}',
                                  checked_at=dt.datetime.now(dt.timezone.utc).isoformat())
                    meta.write_text(json.dumps(active, ensure_ascii=False, indent=2))
        except (OSError, ValueError):
            pass  # Preserve the original failure if metadata cannot be updated.
        raise


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);p.add_argument('--base',required=True);p.add_argument('--root',default='data/etf-build');p.add_argument('--end',required=True);a=p.parse_args();run(a.db,a.base,a.root,a.end)
