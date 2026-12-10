"""Read official issuer NAV history embedded in the public fund page, without JS."""
import datetime as dt
import json
import math
from urllib.parse import urlsplit
from lxml import html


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
