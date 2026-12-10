"""Parse TPEx ETF distributions without inferring missing cash or dates."""
import math

from .parse import roc_date, to_float


def dividend_rows(data, start, end, source):
    if not isinstance(data, list):
        raise ValueError('Unexpected TPEx distribution response')
    rows, exclusions = {}, []
    required = {'stockNo', 'stockName', 'divDate', 'inBaseDate', 'inDate', 'amount'}
    for raw in data:
        if not isinstance(raw, dict) or not required <= raw.keys():
            raise ValueError('Unexpected TPEx distribution schema')
        code = str(raw['stockNo']).strip()
        day = roc_date(raw['divDate'])
        amount = to_float(raw['amount'])
        if not code or day is None:
            raise ValueError('Missing ETF code or ex-dividend date')
        # The API can return future announcements despite requested date bounds.
        if not start <= day <= end:
            exclusions.append({'code': code, 'date': day, 'reason': 'outside_requested_range'})
            continue
        if amount is None:
            exclusions.append({'code': code, 'date': day, 'reason': 'cash_not_announced'})
            continue
        if not math.isfinite(amount) or amount < 0:
            raise ValueError('Invalid TPEx cash distribution')
        row = (code, day, roc_date(raw['inBaseDate']), roc_date(raw['inDate']), amount, source)
        key = row[:2]
        if key in rows and rows[key] != row:
            raise ValueError('Conflicting TPEx cash distribution')
        rows[key] = row
    return list(rows.values()), exclusions


def supplemental_distributions(calculations, distributions):
    """Keep source-confirmed cash events absent from the distribution list.

    Inputs are validated calculation tuples (code, ex-date, previous, reference,
    cash, kind, source) and distribution tuples (code, ex-date, ...). Never
    replace an existing listing or infer its record/payment dates. The output
    remains a separate supplement and is not independent cross-validation.
    """
    from datetime import date
    existing = {row[:2] for row in distributions}
    out = {}
    for code, day, previous, reference, cash, kind, source in calculations:
        date.fromisoformat(day)
        if kind != '息' or not str(source).startswith('https://www.tpex.org.tw/'):
            raise ValueError('Supplement requires an official TPEx cash event')
        if cash is None or not math.isfinite(cash) or cash < 0:
            raise ValueError('Missing/invalid supplemental cash')
        key = (code, day)
        if key in existing:
            continue
        row = (code, '上櫃', day, None, None, cash, source,
               '官方計算有紀錄；配息清單缺漏；基準日與發放日未知')
        if key in out and out[key] != row:
            raise ValueError('Conflicting supplemental cash event')
        out[key] = row
    return list(out.values())
