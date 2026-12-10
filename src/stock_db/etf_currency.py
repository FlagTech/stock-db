"""Separate current dual-currency mappings from dated official FX observations."""
from datetime import date
import math
from .parse import roc_date, to_float


def dual_currency_observations(data, requested_day, source):
    """Do not backdate the current mapping to the historical FX query date."""
    date.fromisoformat(requested_day)
    if str(data.get('stat','')).lower() != 'ok':
        raise ValueError('Unexpected dual-currency status')
    tables = data.get('tables', [])
    mapping = [t for t in tables if t.get('title') == '雙幣ETF代號對照及交易資訊']
    forex = [t for t in tables if t.get('title') == '每日公告匯率']
    if len(mapping) != 1 or len(forex) != 1:
        raise ValueError('Missing or ambiguous dual-currency tables')
    m, fx = mapping[0], forex[0]
    if m.get('fields') != ['代號','簡稱','幣別','交易單位'] * 2:
        raise ValueError('Changed currency mapping schema')
    evidence_day = roc_date(m.get('hints'))
    date.fromisoformat(evidence_day)
    mappings = {}
    for row in m.get('data', []):
        if len(row) != 8:
            raise ValueError('Invalid mapping row')
        for pos in (0,4):
            code, currency = str(row[pos]).strip(), str(row[pos+2]).strip()
            if not code or currency not in ('TWD','CNY','USD'):
                raise ValueError('Unknown currency mapping')
            value = (code,'上市',evidence_day,currency,source)
            if code in mappings and mappings[code] != value:
                raise ValueError('Conflicting currency mapping')
            mappings[code] = value
    if fx.get('fields') != ['日期','人民幣/新台幣','美元/新台幣']:
        raise ValueError('Changed FX schema')
    rates = []
    for row in fx.get('data', []):
        if len(row) != 3:
            raise ValueError('Invalid FX row')
        compact = str(row[0]); day = date.fromisoformat(compact).isoformat()
        if day != requested_day:
            raise ValueError('Wrong FX query date')
        for pos, currency in [(1,'CNY'),(2,'USD')]:
            value = to_float(row[pos])
            if value is None or not math.isfinite(value) or value <= 0:
                raise ValueError('Missing or invalid FX rate')
            rates.append((day,currency,'TWD',value,source))
    return list(mappings.values()), rates
