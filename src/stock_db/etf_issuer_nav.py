"""Read official issuer NAV history embedded in the public fund page, without JS."""
import datetime as dt
import json
import math
from urllib.parse import urlsplit, parse_qs
from lxml import html
import re


def fubon_month_observations(page, source, code, month, acquired_at):
    """Cross-check the public monthly formal NAV table and chart, without JS.

    Return currency-free observations. Currency/existence evidence must be
    reviewed separately before these observations become formal NAV rows.
    """
    url = urlsplit(source)
    if (url.scheme != 'https' or url.netloc != 'websys.fsit.com.tw'
            or url.path != '/FubonETF/Fund/Nav.aspx'
            or parse_qs(url.query) != {'stkId': [code]}):
        raise ValueError('Unverified Fubon monthly NAV source')
    acquired = dt.datetime.fromisoformat(acquired_at).date()
    first = dt.datetime.strptime(month, '%Y%m').date()
    if len(month) != 6 or first > acquired:
        raise ValueError('Invalid or future query month')
    tree = html.fromstring(page)
    names = [' '.join(x.text_content().split()) for x in tree.xpath('//h5')]
    if len(names) != 1 or not names[0].startswith(code + ' / '):
        raise ValueError('Fubon fund identity mismatch')
    selected = tree.xpath('//select[contains(@name,"ddlRange")]/option[@selected]/@value')
    if selected != [month]:
        raise ValueError('Fubon query month was not applied')
    rows = {}
    for tr in tree.xpath('//table//tr'):
        cells = [' '.join(x.text_content().split()) for x in tr.xpath('./td')]
        if not cells or not re.fullmatch(r'\d{4}/\d{2}/\d{2}', cells[0]):
            continue
        table = tr.xpath('ancestor::table[1]')[0]
        header_cells = table.xpath('./thead/tr[1]/*') or table.xpath('./tr[1]/* | ./tbody/tr[1]/*')
        headers = [' '.join(x.text_content().split()) for x in header_cells]
        two_columns = len(cells) == 2 and headers == ['日期', '淨值']
        three_columns = len(cells) == 3 and cells[2] == '淨值組成'
        if not (two_columns or three_columns):
            raise ValueError('Fubon formal NAV row schema changed')
        day = dt.datetime.strptime(cells[0], '%Y/%m/%d').date()
        value = float(cells[1])
        if (day.strftime('%Y%m') != month or day > acquired
                or not math.isfinite(value) or value <= 0 or day in rows):
            raise ValueError('Invalid, duplicate or out-of-range Fubon NAV')
        rows[day] = value
    scripts = tree.xpath('//script[not(@src)]/text()')
    charts = [v for script in scripts for v in re.findall(r"var PermStr\s*=\s*'([^']*)'", script)]
    if len(charts) != 1 or not rows:
        raise ValueError('Fubon formal NAV table/chart missing')
    values = charts[0].split(',')
    if len(values) % 4:
        raise ValueError('Fubon chart schema changed')
    chart = {}
    for i in range(0, len(values), 4):
        day = dt.date(*map(int, values[i:i+3]))
        value = float(values[i+3])
        if day in chart or not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid or duplicate Fubon chart NAV')
        chart[day] = value
    if rows.keys() != chart.keys() or any(abs(value-chart[day]) > 1e-8 for day,value in rows.items()):
        raise ValueError('Fubon formal NAV table/chart conflict')
    return [(code, day.isoformat(), rows[day]) for day in sorted(rows)]


# IDs explicitly exposed in the issuer's public fund catalog (2026-12-10).
YUANTA_FUND_IDS = {'00635U':'2004','00642U':'2005','00673R':'2007',
                   '00674R':'2008','00682U':'2009','00683L':'2010',
                   '00684R':'2011','00706L':'2012','00707R':'2013',
                   '00708L':'2014','00738U':'2015'}


def yuanta_rows(page, source, code, market, acquired_at):
    parsed = urlsplit(source)
    if parsed.scheme != 'https' or parsed.netloc != 'www.yuantafunds.com' or not parsed.path.startswith('/myfund/information/'):
        raise ValueError('Unverified issuer source')
    dt.datetime.fromisoformat(acquired_at)
    payloads = []
    for text in html.fromstring(page).xpath('//script[@type="application/json"]/text()'):
        obj = json.loads(text)
        if isinstance(obj, list):
            payloads.append(obj)
    if len(payloads) != 1:
        raise ValueError('Ambiguous issuer payload')
    values = payloads[0]
    def ref(index):
        if type(index) is not int or not 0 <= index < len(values):
            raise ValueError('Invalid payload reference')
        return values[index]
    headers = [v for v in values if isinstance(v, dict) and {'FUND','Detail','ETFInfo'}.issubset(v)]
    histories = [v for v in values if isinstance(v, dict) and {'NAV','HISTORY','ADJUST_MSG'}.issubset(v)]
    if len(headers) != 1 or len(histories) != 1:
        raise ValueError('Fund identity or NAV history missing')
    details = ref(headers[0]['Detail'])
    if not isinstance(details, list) or len(details) != 1:
        raise ValueError('Ambiguous fund class')
    fund = ref(details[0])
    if ref(fund['STK_CD']) != code or ref(fund['CRNCY_NM']) != '新台幣':
        raise ValueError('Fund code or currency mismatch')
    fund_id, uni = ref(fund['FUND_ID']), ref(fund['UNI_CD'])
    if parsed.path != '/myfund/information/' + fund_id:
        raise ValueError('Fund URL identity mismatch')
    result = {}
    for index in ref(histories[0]['NAV']):
        raw = ref(index)
        day_raw = ref(raw['NAV_DATE'])
        day = dt.datetime.strptime(day_raw, '%Y%m%d').date()
        if ref(raw['NAV_DATE_FORMATED']) != day.strftime('%Y/%m/%d') or day.isoformat() > acquired_at[:10]:
            raise ValueError('NAV date mismatch or future date')
        value = float(ref(raw['NAV_B']))
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid formal NAV')
        row = (code, market, day.isoformat(), value, 'TWD', fund_id, uni,
               None, acquired_at, source)
        if day in result and result[day] != row:
            raise ValueError('Conflicting issuer NAVs')
        result[day] = row
    if not result:
        raise ValueError('Empty NAV history')
    return sorted(result.values(), key=lambda row: row[2])


def jko_rows(detail, history, source, code, market, acquired_at):
    """Keep the issuer's dated, unadjusted formal NAV, including split jumps."""
    parsed = urlsplit(source)
    if parsed.scheme != 'https' or parsed.netloc != 'www.jkoam.com' or parsed.path != '/webapi/api/Fund/GetFundNAVvsPrice':
        raise ValueError('Unverified issuer history source')
    dt.datetime.fromisoformat(acquired_at)
    if detail.get('StatusCode') != 0 or history.get('StatusCode') != 0:
        raise ValueError('Issuer response is not successful')
    info = detail['Entries']['BasicInfo']
    if info.get('StockNo') != code or info.get('IsETF') is not True or info.get('FundCurrencyTypeStr') != '新臺幣':
        raise ValueError('Issuer code, ETF identity or currency mismatch')
    fund_id = info['FundNo']
    inception = dt.datetime.strptime(info['SetUpDt'], '%Y/%m/%d').date()
    result = {}
    for raw in history['Entries']['DataList']:
        if raw.get('CFundNo') != fund_id:
            raise ValueError('History contains another fund')
        day = dt.datetime.strptime(raw['CDataDt'], '%Y/%m/%d').date()
        if day < inception or day.isoformat() > acquired_at[:10]:
            raise ValueError('NAV date outside known existence or in future')
        value = float(raw['CNetValue'])
        if not math.isfinite(value) or value <= 0:
            raise ValueError('Invalid issuer NAV')
        # CPrice and CPremDiscount are separate observations, never substitutes
        # for NAV. A split flag does not authorize rescaling historic NAVs.
        row = (code, market, day.isoformat(), value, 'TWD', fund_id, None,
               None, acquired_at, source)
        if day in result and result[day] != row:
            raise ValueError('Conflicting issuer NAVs')
        result[day] = row
    if not result:
        raise ValueError('Empty issuer NAV history')
    return sorted(result.values(), key=lambda row: row[2])
