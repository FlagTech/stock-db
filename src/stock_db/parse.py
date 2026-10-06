"""官方資料常見格式的轉換：民國年日期、千分位數字、缺值、股號。"""
import datetime as dt
import math
import re

CODE_RE = re.compile(r'^[1-9]\d{3}$')
NULL_TEXT = {'', '-', '--', '---', '－', '－－', '—', 'N/A', 'NA', 'X', 'x', 'nan', 'NaN', 'None'}
TAIPEI = dt.timezone(dt.timedelta(hours=8))   # 台灣無日光節約時間


def now_taipei() -> dt.datetime:
    return dt.datetime.now(TAIPEI)


def today_taipei() -> dt.date:
    return now_taipei().date()


def clean_code(code) -> str:
    if code is None:
        return ''
    if isinstance(code, float):
        if math.isnan(code):
            return ''
        code = int(code)
    return str(code).strip().replace('=', '').replace('"', '')


def is_stock(code) -> bool:
    """普通股：4 位數字且不以 0 開頭。"""
    return bool(CODE_RE.match(clean_code(code)))


def text(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    return None if s in NULL_TEXT else s


def number(v):
    """去千分位逗號與 HTML 標籤後轉成 float；缺值或無法辨識時回傳 None。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else float(v)
    s = re.sub(r'<[^>]*>', '', str(v)).replace(',', '').strip()
    if s in NULL_TEXT:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def to_int(v):
    n = number(v)
    return None if n is None else int(round(n))


def to_float(v):
    return number(v)


def roc_date(v):
    """民國或西元日期轉 YYYY-MM-DD。

    支援 114年09月26日、114/09/26、1140926（民國）與 20250926、2025/09/26（西元）。
    """
    s = text(v)
    if s is None:
        return None
    s = s.replace(' ', '')
    m = (re.fullmatch(r'(\d{2,4})年(\d{1,2})月(\d{1,2})日', s)
         or re.fullmatch(r'(\d{2,4})[/\-.](\d{1,2})[/\-.](\d{1,2})', s))
    if m:
        y, mo, d = map(int, m.groups())
    elif re.fullmatch(r'\d{6,8}', s):
        y, mo, d = int(s[:-4]), int(s[-4:-2]), int(s[-2:])
    else:
        raise ValueError(f'無法辨識的日期：{v!r}')
    if y < 1911:
        y += 1911
    return dt.date(y, mo, d).isoformat()
