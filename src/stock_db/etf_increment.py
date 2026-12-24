"""Daily updates on a downloaded merged snapshot, preserving explicit limitations."""
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
import requests

from . import etf_adjust_batch as adjust
from . import etf_build, etf_events, etf_exright, etf_nav, etf_nav_history
from . import etf_premium, etf_tpex, etf_tpex_events, etf_issuer_nav
from .etf_missing import record_unknown
from .fetch import Fetcher, Blocked
from .parse import to_float, to_int, roc_date


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


class IncrementSession(requests.Session):
    """Annual official reports need a longer read budget than small lookups."""
    def request(self, method, url, **kwargs):
        kwargs['timeout'] = (10, 60)
        return super().request(method, url, **kwargs)


def listed_cash_url(end):
    # Endpoint bounds refer to 公告年度, not the ex-distribution year.
    # A January ex-date may have been announced in the preceding year.
    year=dt.date.fromisoformat(end).year
    return f'https://www.twse.com.tw/rwd/zh/ETF/etfDiv?startDate=2013&endDate={year}&response=json'


def withdrawn_events(previous, current, start, end):
    """Compare only a complete report's explicit requested date range.

    Retain old raw events as evidence, but require review before using an event
    that disappeared from an official snapshot. A changed amount with the same
    key is handled by the independent cash-source and factor validation.
    """
    old={tuple(r[:2]):r for r in previous if start<=r[1]<=end}
    new={tuple(r[:2]):r for r in current if start<=r[1]<=end}
    if len(new)!=len([r for r in current if start<=r[1]<=end]):
        raise ValueError('Duplicate events in official snapshot')
    return [old[key] for key in sorted(old.keys()-new.keys())]


def quarantine_withdrawals(conn, previous, current, start, end, market, source):
    pending=set()
    for row in withdrawn_events(previous,current,start,end):
        code,day=row[:2];reason='官方完整範圍報表已無此事件，保留原始紀錄待核實'
        conn.execute('INSERT OR REPLACE INTO ETF增量待核實 VALUES(?,?,?,?,?)',
                     (code,market,day,reason,json.dumps({'source':source,'previous':row},ensure_ascii=False)))
        invalidate(conn,code,market,reason)
        pending.add((code,market))
    return pending


def invalidate(conn, code, market, reason):
    """Keep raw observations; never leave stale derived values usable."""
    conn.execute('UPDATE ETF還原價 SET 可用=0,還原收盤價=NULL WHERE 代號=? AND 市場=?', (code,market))
    conn.execute("UPDATE ETF還原涵蓋 SET 狀態='增量待核實' WHERE 代號=? AND 市場=?", (code,market))
    conn.execute('INSERT OR REPLACE INTO ETF還原未完成 VALUES(?,?,?,?)', (code,market,reason,now()))
    table = 'ETF上櫃日頻' if market == '上櫃' else 'ETF日頻'
    lo,hi = conn.execute(f'SELECT MIN(日期),MAX(日期) FROM {table} WHERE 代號=?', (code,)).fetchone()
    conn.execute('INSERT OR REPLACE INTO ETF資料缺漏 VALUES(?,?,?,?,?,?,0)', (code,market,lo,hi,None,reason))
    if lo and hi:
        record_unknown(conn,code,market,lo,hi,reason,now())


def listed_rows(data, day, codes, source):
    if data.get('stat') != 'OK' or data.get('date') != day.replace('-',''):
        raise ValueError('Wrong listed ETF quote date/status')
    tables = [t for t in data.get('tables',[]) if '每日收盤行情' in (t.get('title') or '')]
    if len(tables) != 1:
        raise ValueError('Missing listed ETF quote table')
    table = tables[0]; rows=[]
    for raw in table['data']:
        if len(raw) != len(table['fields']):
            raise ValueError('Listed quote row length changed')
        v=dict(zip(table['fields'],raw));code=v['證券代號'].strip()
        if code not in codes:
            continue
        prices=[to_float(v[k]) for k in ('開盤價','最高價','最低價','收盤價')]
        if all(x is not None for x in prices) and not (prices[2]<=prices[0]<=prices[1] and prices[2]<=prices[3]<=prices[1]):
            raise ValueError('Invalid listed ETF OHLC')
        rows.append((code,'上市',day,*prices,to_int(v['成交股數']),to_int(v['成交金額']),source))
    if not rows:
        raise ValueError('No listed ETF quotations on official trading day')
    if len({r[0] for r in rows}) != len(rows):
        raise ValueError('Duplicate listed ETF quotation')
    return rows


def ingest_nav(conn, rows):
    """Replace a same-source revision and its derived premium together."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='ETF淨值待核實'").fetchone():
        blocked = set(conn.execute('SELECT 代號,市場,日期,幣別 FROM ETF淨值待核實'))
        rows = [r for r in rows if (*r[:3], r[4]) not in blocked]
    if not rows:return
    lo=min(r[2] for r in rows);hi=max(r[2] for r in rows)
    quotes=list(conn.execute("SELECT 代號,市場,日期,收盤價 FROM ETF日頻 WHERE 日期 BETWEEN ? AND ? UNION ALL SELECT 代號,'上櫃',日期,收盤價 FROM ETF上櫃日頻 WHERE 日期 BETWEEN ? AND ?",(lo,hi,lo,hi)))
    etf_premium.premiums([],quotes,{})  # Validate all quote keys/prices once.
    quotes_by_key = {(r[0],r[1],r[2]): r for r in quotes}
    observed={(k,m,d):ccy for k,m,d,ccy in conn.execute('SELECT 代號,市場,證據日期,幣別 FROM ETF交易幣別觀測')}
    # Currency evidence is date-specific; never extrapolate a current mapping.
    for r in rows:
        code,market,day,nav,ccy=r[:5]
        quote = quotes_by_key.get((code,market,day))
        valid,missing=etf_premium.premiums([r[:5]],[quote] if quote else [],{(code,market):observed[(code,market,day)]} if (code,market,day) in observed else {})
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='ETF基本資料'").fetchone():
            ipo=conn.execute('SELECT 掛牌日期 FROM ETF基本資料 WHERE 代號=? AND 市場=?',(code,market)).fetchone()
            if ipo and ipo[0] and day<ipo[0]:
                valid=[];missing=[(code,market,day,ccy,'掛牌前，不適用當日市場折溢價')]
        conn.execute('INSERT OR REPLACE INTO ETF正式淨值 VALUES(?,?,?,?,?,?,?,?,?,?)', r)
        conn.execute('DELETE FROM ETF折溢價 WHERE 代號=? AND 市場=? AND 日期=? AND 幣別=?',(code,market,day,ccy))
        conn.execute('DELETE FROM ETF折溢價缺漏 WHERE 代號=? AND 市場=? AND 日期=? AND 淨值幣別=?',(code,market,day,ccy))
        conn.executemany('INSERT INTO ETF折溢價 VALUES(?,?,?,?,?,?,?)',valid)
        conn.executemany('INSERT INTO ETF折溢價缺漏 VALUES(?,?,?,?,?)',missing)


def classify_no_trade_nav(conn):
    """Separate official zero-trade quotes from absent source observations.

    A NULL volume is unknown. Require both explicitly reported volume and amount
    to be zero, and never override prelisting or currency limitations.
    """
    count=0
    for table,market,volume,amount in [('ETF日頻','上市','成交單位數','成交金額'),
                                      ('ETF上櫃日頻','上櫃','成交量原值','成交金額原值')]:
        columns={r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        if not {volume,amount,'收盤價'}.issubset(columns):
            continue
        market_clause='AND q.市場=d.市場' if '市場' in columns else ''
        cursor=conn.execute(f"""UPDATE ETF折溢價缺漏 AS d SET 原因=?
            WHERE d.市場=? AND d.原因='無當日有值收盤價；未沿用前次價格'
            AND EXISTS(SELECT 1 FROM {table} q WHERE q.代號=d.代號
                       AND q.日期=d.日期 {market_clause} AND q.收盤價 IS NULL
                       AND q.{volume}=0 AND q.{amount}=0)""",
            ('官方行情成交量及金額為0、無收盤價，不計算當日折溢價',market))
        count+=cursor.rowcount
    return count


def refresh_adjusted(conn, end, extra_pending=()):
    calendar={r[0] for r in conn.execute('SELECT 日期 FROM 交易日 WHERE 日期<=?',(end,))}
    blocked={(k,m) for k,m in conn.execute('SELECT 代號,市場 FROM ETF還原未完成')} | set(extra_pending)
    windows={}
    for code,market,stop,proof in conn.execute("SELECT 代號,市場,迄日,驗證證據 FROM ETF還原涵蓋 WHERE 狀態='區間驗證完成' ORDER BY 迄日"):
        windows[(code,market)] = json.loads(proof)
    quoted={(k,m) for k,m in conn.execute("SELECT DISTINCT 代號,市場 FROM ETF日頻 UNION SELECT DISTINCT 代號,'上櫃' FROM ETF上櫃日頻")}
    passed=[];failed=[]
    for code,market in sorted(quoted):
        if (code,market) in blocked or (code,market) not in windows:
            prior=conn.execute('SELECT 原因 FROM ETF還原未完成 WHERE 代號=? AND 市場=?',(code,market)).fetchone()
            invalidate(conn,code,market,prior[0] if prior else '新商品或新分割尚未核實歷史事件')
            failed.append(code);continue
        try:
            proof=windows[(code,market)]
            quotes=list(conn.execute('SELECT 日期,收盤價 FROM ETF日頻 WHERE 代號=? AND 市場=? ORDER BY 日期',(code,market)))
            if market=='上櫃':
                quotes+=list(conn.execute('SELECT 日期,收盤價 FROM ETF上櫃日頻 WHERE 代號=? ORDER BY 日期',(code,)))
                refs=list(conn.execute('SELECT 日期,除息前參考價格,現金股利 FROM ETF上櫃除息參考價 WHERE 代號=?',(code,)))
                payouts=list(conn.execute('SELECT 除息日,每單位配息 FROM ETF上櫃配息 WHERE 代號=?',(code,)))
                payouts+=list(conn.execute('SELECT 除息日,每單位配息 FROM ETF配息補充事件 WHERE 代號=? AND 市場=?',(code,market)))
            else:
                refs=list(conn.execute('SELECT 日期,除息前參考價格,權值息值 FROM ETF除息參考價 WHERE 代號=?',(code,)))
                payouts=list(conn.execute('SELECT 除息日,每單位配息 FROM ETF配息 WHERE 代號=?',(code,)))
            fixes=list(conn.execute('SELECT 原始日期,實際除息日,每單位配息,來源,驗證證據 FROM ETF除息日期核實 WHERE 代號=? AND 市場=?',(code,market)))
            refs,payouts=adjust.verified_cash_dates(refs,payouts,fixes,calendar)
            fx=list(conn.execute('SELECT 除息日,除息口徑台幣,發放口徑台幣,港幣配息,事前公告來源,發放公告來源,驗證證據 FROM ETF配息口徑核實 WHERE 代號=? AND 市場=?',(code,market)))
            payouts=adjust.verified_price_cash(code,refs,payouts,fx)
            splits=list(conn.execute('SELECT 最後交易日,停牌起日,停牌迄日,恢復交易日,新單位對舊單位比例 FROM ETF分割 WHERE 代號=?',(code,)))
            # The previous proof can include separately evidenced delisting dates.
            termination=proof.get('termination')
            stop=min(end,termination['last_trading_day']) if termination else end
            if termination and any(d>stop for d,v in quotes):raise ValueError('終止後仍有行情')
            series,checks=adjust.verify_window(quotes,calendar,proof['official_ipo'],'2013-01-01',stop,refs,payouts,splits)
            proof.update(checks,checked_at=now(),window_end=stop)
            conn.executemany('INSERT OR REPLACE INTO ETF還原價 VALUES(?,?,?,?,?,?)',[(code,market,d,f,v,int(v is not None)) for d,f,v in series])
            conn.execute('INSERT OR REPLACE INTO ETF還原涵蓋 VALUES(?,?,?,?,?,?,?,?)',(code,market,'2013-01-01',stop,'區間驗證完成',checks['cash_events'],checks['split_events'],json.dumps(proof,ensure_ascii=False)))
            passed.append(code)
        except ValueError as exc:
            invalidate(conn,code,market,str(exc));failed.append(code)
    return {'verified_codes':len(passed),'explicitly_unavailable_codes':len(failed)}


def update(conn, end, root, fetcher=None):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='ETF日頻'").fetchone():
        return None
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    f=fetcher or Fetcher(retries=1)
    if fetcher is None:f.session=IncrementSession()
    conn.execute('CREATE TABLE IF NOT EXISTS ETF增量來源紀錄(來源 TEXT,取得時間 TEXT,SHA256 TEXT,內容 TEXT,PRIMARY KEY(來源,取得時間))')
    conn.execute('CREATE TABLE IF NOT EXISTS ETF增量待核實(代號 TEXT,市場 TEXT,日期 TEXT,原因 TEXT,原始內容 TEXT,PRIMARY KEY(代號,市場,日期,原因))')
    conn.commit()
    before_nav=conn.execute('SELECT COUNT(*) FROM ETF正式淨值').fetchone()[0]
    before_premiums=conn.execute('SELECT COUNT(*) FROM ETF折溢價').fetchone()[0]
    def get(url,label,request_body=None):
        if request_body is None:
            data=f.get_json(url,label)
        else:
            response=f.request('POST',url,label,json=request_body)
            if response.status_code!=200:raise ValueError('Official issuer HTTP status: '+str(response.status_code))
            try:data=response.json()
            except ValueError:raise Blocked(label+': official JSON endpoint returned non-JSON') from None
        body=json.dumps(data,ensure_ascii=False)
        with conn:conn.execute('INSERT INTO ETF增量來源紀錄 VALUES(?,?,?,?)',(url,now(),hashlib.sha256(body.encode()).hexdigest(),body))
        return data
    def get_html(url,label,encoding,**kwargs):
        text=f.get_html(url,label,encoding,**kwargs)
        if text is None:raise ValueError('Missing official HTML source: '+label)
        with conn:conn.execute('INSERT INTO ETF增量來源紀錄 VALUES(?,?,?,?)',
                               (url,now(),hashlib.sha256(text.encode()).hexdigest(),text))
        return text
    # Keep current and historic codes; refreshing the registry cannot delete history.
    for market,mode in [('上市',2),('上櫃',4)]:
        url=f'https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}'
        page=get_html(url,'ETF current registry '+market,'cp950')
        rows=etf_build.registry(page,market,url)
        with conn:conn.executemany('INSERT OR REPLACE INTO ETF基本資料 VALUES(?,?,?,?,?)',rows)
    codes={k for k, in conn.execute('SELECT 代號 FROM ETF基本資料 UNION SELECT 代號 FROM ETF日頻 UNION SELECT 代號 FROM ETF上櫃日頻')}
    end=dt.date.fromisoformat(end).isoformat()
    days=[r[0] for r in conn.execute('SELECT 日期 FROM 交易日 WHERE 日期<=? ORDER BY 日期',(end,))]
    added={'listed':0,'otc':0,'nav_observations':0}
    pending=set()
    for source,market in [('TWSE_ETF_HISTORY','上市'),('TPEX_ETF_HISTORICAL','上櫃')]:
        done={r[0] for r in conn.execute('SELECT 日期 FROM ETF抓取紀錄 WHERE 來源=?',(source,))}
        if not done:raise ValueError('ETF增量需要既有歷史基準')
        for day in [d for d in days if d>max(done)]:
            url=('https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date='+day.replace('-','')+'&type=ALLBUT0999&response=json' if market=='上市' else 'https://www.tpex.org.tw/www/zh-tw/ETFReport/historical?type=Daily&cate=all&date='+day.replace('-','/')+'&response=json')
            data=get(url,source+' '+day)
            rows=listed_rows(data,day,codes,url) if market=='上市' else etf_tpex.parse(data,day,url)
            with conn:
                if market=='上市':conn.executemany('INSERT OR REPLACE INTO ETF日頻 VALUES(?,?,?,?,?,?,?,?,?,?)',rows)
                else:conn.executemany('INSERT OR REPLACE INTO ETF上櫃日頻 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',rows)
                conn.execute('INSERT INTO ETF抓取紀錄 VALUES(?,?,?)',(source,day,len(rows)))
            added['listed' if market=='上市' else 'otc']+=len(rows)
    # Re-read current-year cash events, retaining previous years and raw revisions.
    start=end[:4]+'-01-01';compact=lambda s:s.replace('-','');slash=lambda s:s.replace('-','/')
    url=listed_cash_url(end)
    listed=etf_events.dividend_rows(get(url,'ETF listed cash'),start,end,url)
    with conn:
        pending |= quarantine_withdrawals(conn,list(conn.execute('SELECT 代號,除息日 FROM ETF配息')),listed,start,end,'上市',url)
    url='https://info.tpex.org.tw/api/etfExDiv';otc,excluded=etf_tpex_events.dividend_rows(get(url,'ETF OTC cash'),start,end,url)
    with conn:
        pending |= quarantine_withdrawals(conn,list(conn.execute('SELECT 代號,除息日 FROM ETF上櫃配息')),otc,start,end,'上櫃',url)
        conn.executemany('INSERT OR REPLACE INTO ETF配息 VALUES(?,?,?,?,?,?)',listed)
        conn.executemany('INSERT OR REPLACE INTO ETF上櫃配息 VALUES(?,?,?,?,?,?)',otc)
    url=f'https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={compact(start)}&endDate={compact(end)}&response=json'
    d=get(url,'ETF listed cash reference');refs=[] if d.get('stat')=='很抱歉，沒有符合條件的資料!' else etf_exright.calculation_rows(d,start,end,codes,url)
    with conn:
        pending |= quarantine_withdrawals(conn,list(conn.execute('SELECT 代號,日期 FROM ETF除息參考價')),refs,start,end,'上市',url)
        conn.executemany('INSERT OR REPLACE INTO ETF除息參考價 VALUES(?,?,?,?,?,?,?)',refs)
    url=f'https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate={slash(start)}&endDate={slash(end)}&response=json'
    refs=etf_exright.tpex_calculation_rows(get(url,'ETF OTC cash reference'),start,end,codes,url)
    with conn:
        pending |= quarantine_withdrawals(conn,list(conn.execute('SELECT 代號,日期 FROM ETF上櫃除息參考價')),refs,start,end,'上櫃',url)
        conn.executemany('INSERT OR REPLACE INTO ETF上櫃除息參考價 VALUES(?,?,?,?,?,?,?,NULL)',refs)
    url=f'https://www.twse.com.tw/rwd/zh/split/TWTCAU?startDate=20130101&endDate={compact(end)}&response=json'
    d=get(url,'ETF split report')
    if d.get('stat')!='OK' or d.get('fields',[])[:2]!=['恢復買賣日期','ETF代號']:raise ValueError('Changed ETF split report')
    known={(k,day):price for k,day,price in conn.execute('SELECT 代號,恢復交易日,官方恢復買賣參考價 FROM ETF分割')}
    for row in d['data']:
        day=roc_date(row[0]);code=str(row[1]).strip()
        if (code,day) not in known or to_float(row[5]) != known[(code,day)]:
            pending.add((code,'上市'))
            with conn:conn.execute('INSERT OR REPLACE INTO ETF增量待核實 VALUES(?,?,?,?,?)',(code,'上市',day,'新分割需核實官方比例/停牌日期',json.dumps(row,ensure_ascii=False)))
    for kind in ['etfSplitRslt','etfRvsRslt']:
        url=f'https://www.tpex.org.tw/www/zh-tw/bulletin/{kind}?startDate=2021/06/01&endDate={slash(end)}&response=json'
        d=get(url,kind)
        if str(d.get('stat','')).lower()!='ok' or d.get('date')!='20210601~'+compact(end) or len(d.get('tables',[]))!=1:raise ValueError('Changed OTC split results')
        t=d['tables'][0]
        if t.get('totalCount')!=len(t.get('data',[])):raise ValueError('Incomplete OTC split results')
        if t['data'] and t.get('fields',[])[:2]!=['恢復買賣日期','證券代號']:raise ValueError('Changed OTC split fields')
        for row in t['data']:
            day=roc_date(row[0]);code=str(row[1]).strip()
            if (code,day) not in known or to_float(row[4]) != known[(code,day)]:
                pending.add((code,'上櫃'))
                with conn:conn.execute('INSERT OR REPLACE INTO ETF增量待核實 VALUES(?,?,?,?,?)',(code,'上櫃',day,'新分割需核實官方比例/停牌日期',json.dumps(row,ensure_ascii=False)))
    markets=dict(conn.execute("SELECT 代號,市場 FROM ETF基本資料 UNION SELECT 代號,市場 FROM ETF日頻 UNION SELECT 代號,'上櫃' FROM ETF上櫃日頻"))
    # Revisit recent days because NAVs arrive after the quote date; do not mark
    # an incomplete preview final just because a request returned some rows.
    newest=conn.execute('SELECT MAX(淨值日) FROM ETF正式淨值').fetchone()[0]
    first=min(dt.date.fromisoformat(newest),dt.date.fromisoformat(end))-dt.timedelta(days=2)
    page=get_html(etf_nav_history.URL,'SITCA NAV form','utf-8')
    for i in range((dt.date.fromisoformat(end)-first).days+1):
        day=(first+dt.timedelta(days=i)).isoformat()
        page=get_html(etf_nav_history.URL,'SITCA NAV '+day,'utf-8',method='POST',data=etf_nav_history.form_data(page,day))
        rows,excluded=etf_nav_history.history_rows(page,day,markets,now())
        (root/(day+'-nav.html')).write_text(page)
        with conn:ingest_nav(conn,rows)
        added['nav_observations']+=len(rows)
    url=etf_nav.FUTURES_API_SOURCE
    rows=etf_nav.futures_api_rows(get(url,'TDCC futures NAV'),markets,now())
    with conn:ingest_nav(conn,[r for r in rows if r[2]<=end])
    # Issuer history supplies formal futures NAVs when TDCC's export is stale.
    # Preserve existing provenance; conflicting independent values require review.
    added['issuer_nav_new_rows']=0
    added['issuer_latest_observations']={}
    for issuer_code,fund_id in sorted(etf_issuer_nav.YUANTA_FUND_IDS.items()):
        issuer_url='https://www.yuantafunds.com/myfund/information/'+fund_id
        issuer_rows=etf_issuer_nav.yuanta_rows(get_html(issuer_url,'Yuanta '+issuer_code+' formal NAV','utf-8'),issuer_url,issuer_code,markets[issuer_code],now())
        issuer_rows=[r for r in issuer_rows if r[2]<=end]
        old={r[0]:r[1] for r in conn.execute('SELECT 淨值日,每單位淨值 FROM ETF正式淨值 WHERE 代號=? AND 幣別=?',(issuer_code,'TWD'))}
        if any(r[2] in old and abs(old[r[2]]-r[3])>1e-9 for r in issuer_rows):
            raise ValueError(issuer_code+' issuer NAV conflicts with existing independent NAV; review required')
        with conn:ingest_nav(conn,[r for r in issuer_rows if r[2] not in old])
        added['issuer_nav_new_rows']+=conn.execute('SELECT COUNT(*) FROM ETF正式淨值 WHERE 代號=? AND 幣別=?',(issuer_code,'TWD')).fetchone()[0]-len(old)
        added['issuer_latest_observations'][issuer_code]=max((r[2] for r in issuer_rows),default=None)
    for issuer_code,fund_id in [('00763U','51'),('00715L','39')]:
        detail_url='https://www.jkoam.com/webapi/api/Fund/GetFundDetail'
        issuer_url='https://www.jkoam.com/webapi/api/Fund/GetFundNAVvsPrice'
        detail=get(detail_url,'JKO '+issuer_code+' fund identity',{'FundNo':fund_id,'IsPreview':False})
        history=get(issuer_url,'JKO '+issuer_code+' formal NAV',{'FundNo':fund_id,'IsPreview':False,'SDate':'2012-12-31T16:00:00.000Z','EDate':end+'T15:59:59.000Z','isDesc':False})
        issuer_rows=etf_issuer_nav.jko_rows(detail,history,issuer_url,issuer_code,markets[issuer_code],now())
        issuer_rows=[r for r in issuer_rows if r[2]<=end]
        old={r[0]:r[1] for r in conn.execute('SELECT 淨值日,每單位淨值 FROM ETF正式淨值 WHERE 代號=? AND 幣別=?',(issuer_code,'TWD'))}
        if any(r[2] in old and abs(old[r[2]]-r[3])>1e-9 for r in issuer_rows):
            raise ValueError(issuer_code+' issuer NAV conflicts with independent NAV; review required')
        with conn:ingest_nav(conn,[r for r in issuer_rows if r[2] not in old])
        added['issuer_nav_new_rows']+=conn.execute('SELECT COUNT(*) FROM ETF正式淨值 WHERE 代號=? AND 幣別=?',(issuer_code,'TWD')).fetchone()[0]-len(old)
        added['issuer_latest_observations'][issuer_code]=max((r[2] for r in issuer_rows),default=None)
    with conn:added['zero_trade_nav_classified']=classify_no_trade_nav(conn)
    with conn:result=refresh_adjusted(conn,end,pending)
    with conn:
        conn.execute("UPDATE ETF發布限制 SET 缺漏說明=? WHERE 類別='還原價'",
                     (f"本輪{result['verified_codes']}檔區間驗證完成；{result['explicitly_unavailable_codes']}檔明示缺漏，不提供可用還原價。原始缺值保留，非配息再投資總報酬。",))
    after_nav=conn.execute('SELECT COUNT(*) FROM ETF正式淨值').fetchone()[0]
    after_premiums=conn.execute('SELECT COUNT(*) FROM ETF折溢價').fetchone()[0]
    result.update(added,through=end,checked_at=now(),nav_complete=False,all_history_complete=False,
                  new_nav_rows=after_nav-before_nav,premium_row_delta=after_premiums-before_premiums,
                  futures_api_latest_observation=max((r[2] for r in rows),default=None))
    with conn:
        quoted_codes=conn.execute("SELECT COUNT(*) FROM (SELECT 代號 FROM ETF日頻 UNION SELECT 代號 FROM ETF上櫃日頻)").fetchone()[0]
        for category,table in [('上市行情','ETF日頻'),('上櫃行情','ETF上櫃日頻')]:
            latest=conn.execute('SELECT MAX(日期) FROM '+table).fetchone()[0]
            conn.execute('UPDATE ETF發布限制 SET 缺漏說明=? WHERE 類別=?',('官方已取得行情至'+latest+'；原始NULL與成交單位保留，不以首末觀測代替官方存續日期。',category))
        conn.execute('UPDATE ETF發布限制 SET 缺漏說明=? WHERE 類別=?',(str(quoted_codes)+'個有行情代號；名稱及存續歷史未全面核實，00716R官方最後交易日未知，不宣稱全存續史完整。','歷史商品涵蓋'))
    with conn:
        for category,text in conn.execute("SELECT 類別,說明 FROM ETF涵蓋說明 WHERE 類別 IN ('淨值涵蓋說明','折溢價')").fetchall():
            text=re.sub(r'目前正式淨值合計\d+筆',f'目前正式淨值合計{after_nav}筆',text)
            text=re.sub(r'計算，共\d+筆',f'計算，共{after_premiums}筆',text)
            conn.execute('UPDATE ETF涵蓋說明 SET 說明=? WHERE 類別=?',(text,category))
        conn.execute('CREATE TABLE IF NOT EXISTS ETF每日更新紀錄(執行時間 TEXT PRIMARY KEY,截止日期 TEXT,狀態 TEXT,摘要JSON TEXT)')
        conn.execute('INSERT INTO ETF每日更新紀錄 VALUES(?,?,?,?)',
                     (result['checked_at'],end,'增量完成，保留已標示缺漏',json.dumps(result,ensure_ascii=False)))
    (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print('ETF incremental:',json.dumps(result,ensure_ascii=False),flush=True)
    return result
