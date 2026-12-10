"""Import dated official SITCA NAV snapshots without inventing publication times."""
import csv
import datetime as dt
import io
import math

SOURCE = 'https://www.sitca.org.tw/MemberK0000/F/03/nav.csv'
CATALOG = 'https://data.gov.tw/dataset/11109'
FUTURES_SOURCE = 'https://opendata.tdcc.com.tw/getOD.ashx?id=5-4'
FUTURES_API_SOURCE = 'https://openapi.tdcc.com.tw/v1/opendata/5-4'
SCHEMA = '''CREATE TABLE IF NOT EXISTS ETF正式淨值(
代號 TEXT,市場 TEXT,淨值日 TEXT,每單位淨值 REAL,幣別 TEXT,
基金代號 TEXT,基金統編 TEXT,公告時間 TEXT,取得時間 TEXT,來源 TEXT,
PRIMARY KEY(代號,市場,淨值日,幣別));'''


def snapshot_rows(text, markets, acquired_at):
    """Only accept securities independently classified as ETFs by official sources.

    A snapshot can mix NAV dates. CSV date is never replaced with the fetch date.
    No publication timestamp or premium is implied by the daily update frequency.
    """
    dt.datetime.fromisoformat(acquired_at)
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    required = {'日期', '受益憑證代號', '基金淨值', '幣別', '基金代號', '基金統編'}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError('SITCA NAV schema changed or response is not CSV')
    result = {}
    for raw in reader:
        code = raw['受益憑證代號'].strip()
        if code not in markets:
            continue
        day = raw['日期'].strip()
        if len(day) != 8 or not day.isascii() or not day.isdigit():
            raise ValueError(f'{code}: NAV date must contain the full year')
        day = dt.datetime.strptime(day, '%Y%m%d').date().isoformat()
        value = float(raw['基金淨值'].replace(',', '').strip())
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'{code}: invalid NAV')
        currency = raw['幣別'].strip()
        if not currency or not currency.isascii() or not currency.isalpha():
            raise ValueError(f'{code}: invalid currency')
        row = (code, markets[code], day, value, currency,
               raw['基金代號'].strip(), raw['基金統編'].strip(),
               None, acquired_at, SOURCE)
        key = row[:3] + (currency,)
        if key in result and result[key] != row:
            raise ValueError(f'{code}: conflicting NAV values for {day}')
        result[key] = row
    if not result:
        raise ValueError('No independently classified ETF NAVs in snapshot')
    return list(result.values())


def import_snapshot(connection, text, markets, acquired_at):
    rows = snapshot_rows(text, markets, acquired_at)
    # Validate the entire snapshot before beginning any writes.
    with connection:
        connection.execute(SCHEMA)
        connection.executemany('INSERT OR REPLACE INTO ETF正式淨值 VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
    return len(rows)


def futures_snapshot_rows(text, markets, acquired_at):
    """TDCC data date describes the export; use the separate NAV date for valuation.

    Keep the original export alongside the database for its data-date provenance.
    Non-ETF futures trust funds are excluded through the same independent registry.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    required = {'資料日期', '基金代碼', '基金名稱', '計價幣別', '淨值', '淨值日'}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError('TDCC NAV schema changed or response is not CSV')
    canonical = io.StringIO()
    writer = csv.writer(canonical)
    writer.writerow(['日期', '受益憑證代號', '基金淨值', '幣別', '基金代號', '基金統編'])
    for raw in reader:
        # The export date is not a publication timestamp or a NAV date.
        dt.datetime.strptime(raw['資料日期'], '%Y%m%d')
        writer.writerow([raw['淨值日'], raw['基金代碼'], raw['淨值'],
                         raw['計價幣別'], raw['基金代碼'], ''])
    rows = snapshot_rows(canonical.getvalue(), markets, acquired_at)
    return [row[:9] + (FUTURES_SOURCE,) for row in rows]


def futures_api_rows(data, markets, acquired_at):
    """Read the catalog-documented TDCC JSON export with the CSV date semantics.

    The official API currently prefixes the export-date key with a BOM. Only
    that encoding marker is normalized; missing or conflicting keys are errors.
    """
    fields = ('資料日期', '基金代碼', '基金名稱', '計價幣別', '淨值', '淨值日')
    if not isinstance(data, list) or not data:
        raise ValueError('TDCC API response must be a nonempty array')
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(fields)
    for raw in data:
        if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
            raise ValueError('TDCC API row must be an object')
        normalized = {k.lstrip('\ufeff'): v for k, v in raw.items()}
        if len(normalized) != len(raw) or not set(fields).issubset(normalized):
            raise ValueError('TDCC API schema changed or keys conflict')
        if not all(isinstance(normalized[k], str) for k in fields):
            raise ValueError('TDCC API fields must contain strings')
        writer.writerow([normalized[k] for k in fields])
    rows = futures_snapshot_rows(text.getvalue(), markets, acquired_at)
    return [row[:9] + (FUTURES_API_SOURCE,) for row in rows]
