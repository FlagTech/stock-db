"""Official ETF ex-distribution calculation records, independent of payout lists.

These records verify event dates, amounts and official reference prices. Their
presence does not by itself establish complete dividend or split coverage.
"""
import math
from datetime import date

from .parse import roc_date, to_float

FIELDS = ('資料日期', '股票代號', '除權息前收盤價', '除權息參考價', '權值+息值', '權/息')


def calculation_rows(data, start, end, known_codes, source):
    """Keep only independently classified ETFs and reject ambiguous event data."""
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError('Invalid event date range')
    if data.get('stat') != 'OK' or not set(FIELDS) <= set(data.get('fields', [])):
        raise ValueError('Unexpected ex-distribution calculation schema')
    fields = data['fields']
    if len(fields) != len(set(fields)):
        raise ValueError('Duplicate calculation field names')
    idx = {name: fields.index(name) for name in FIELDS}
    result = {}
    for raw in data.get('data', []):
        if len(raw) != len(fields):
            raise ValueError('Invalid calculation row length')
        code = str(raw[idx['股票代號']]).strip()
        if code not in known_codes:
            continue
        day = roc_date(raw[idx['資料日期']])
        date.fromisoformat(day)
        if not start <= day <= end:
            raise ValueError('Calculation date outside requested range')
        prev, ref, amount = [to_float(raw[idx[name]]) for name in FIELDS[2:5]]
        if any(v is None or not math.isfinite(v) for v in (prev, ref, amount)):
            raise ValueError('Missing or non-finite calculation price/amount')
        if prev <= 0 or ref <= 0 or amount < 0:
            raise ValueError('Invalid calculation price/amount')
        kind = str(raw[idx['權/息']]).strip()
        if kind not in ('息', '權', '權息', '權+息'):
            raise ValueError('Unknown calculation event kind')
        row = (code, day, prev, ref, amount, kind, source)
        key = row[:2]
        if key in result and result[key] != row:
            raise ValueError('Conflicting calculation events')
        result[key] = row
    return list(result.values())


def tpex_calculation_rows(data, start, end, known_codes, source, *, conflicts=None):
    """Normalize the TPEx full-range report without accepting partial pages."""
    expected = start.replace('-', '')+'~'+end.replace('-', '')
    if str(data.get('stat', '')).lower() != 'ok' or data.get('date') != expected:
        raise ValueError('Wrong TPEx status or query date')
    tables = data.get('tables', [])
    if len(tables) != 1:
        raise ValueError('Ambiguous TPEx calculation table')
    table = tables[0]
    fields = table.get('fields', [])
    needed = ['除權息日期','代號','除權息前收盤價','除權息參考價','權值+息值','權/息']
    if not set(needed + ['現金股利','權值','息值']) <= set(fields) or len(set(fields)) != len(fields):
        raise ValueError('Changed TPEx calculation schema')
    raw = table.get('data', [])
    if table.get('totalCount') != len(raw):
        raise ValueError('Incomplete TPEx calculation page')
    rows = []
    kinds = {'除息':'息','除權':'權','除權息':'權息'}
    for row in raw:
        if len(row) != len(fields):
            raise ValueError('Invalid TPEx calculation row length')
        selected = [row[fields.index(name)] for name in needed]
        if str(selected[1]).strip() not in known_codes:
            continue
        if selected[-1] not in kinds:
            raise ValueError('Unknown TPEx event kind')
        # Older reports round 權值+息值 to cents, while 現金股利/息值
        # preserve the actual distribution precision. Never derive cash from
        # the rounded reference-price difference or rounded total column.
        cash = to_float(row[fields.index('現金股利')])
        interest = to_float(row[fields.index('息值')])
        # Old 权值 cells can contain a -0.01 rounding residual even for
        # events explicitly classified 除息. Do not treat that as a rights issue.
        if selected[-1] != '除息':
            raise ValueError('ETF non-cash rights event needs separate review')
        if cash is None or interest is None or abs(cash-interest) > 1e-8:
            if conflicts is None:
                raise ValueError('Conflicting TPEx cash distribution fields')
            conflicts.append({'code':str(selected[1]).strip(),
                              'date':roc_date(selected[0]),'cash':cash,
                              'interest':interest,'source':source,'raw':row})
            continue  # Explicitly quarantined; neither amount is selected.
        selected[4] = cash
        selected[-1] = kinds[selected[-1]]
        rows.append(selected)
    return calculation_rows({'stat':'OK','fields':list(FIELDS),'data':rows},
                            start,end,known_codes,source)
