"""有禮貌的抓取：同一網站間隔至少 3 秒、失敗重試、偵測疑似封鎖。"""
import random
import time
from urllib.parse import urlparse

import requests

HEADERS = {'User-Agent': 'Mozilla/5.0'}
BLOCK_MARKERS = ('查詢過於頻繁', 'FOR SECURITY REASONS', 'THE PAGE CANNOT BE ACCESSED', '頁面無法執行')


class FetchError(Exception):
    """重試後仍失敗；記入抓取紀錄為「失敗」，下次再補抓。"""


class Blocked(Exception):
    """疑似被暫時封鎖；必須停止整個程式。"""


class Fetcher:
    def __init__(self, delay=3.0, jitter=1.5, retries=3, max_fail_streak=3):
        self.delay = max(delay, 3.0)
        self.jitter = jitter
        self.retries = retries
        self.max_fail_streak = max_fail_streak
        self.fail_streak = 0
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self._last = {}

    def _wait(self, host):
        last = self._last.get(host)
        if last is not None:
            remain = last + self.delay + random.uniform(0, self.jitter) - time.monotonic()
            if remain > 0:
                time.sleep(remain)

    def request(self, method, url, label, **kw):
        """回傳 Response（含 404，交給呼叫端判斷）；其餘錯誤重試，最後拋出例外。"""
        host = urlparse(url).netloc
        reason = ''
        for attempt in range(1, self.retries + 1):
            self._wait(host)
            try:
                r = self.session.request(method, url, timeout=60, **kw)
            except requests.RequestException as exc:
                reason = f'連線錯誤（{type(exc).__name__}）'
            else:
                if r.status_code in (403, 429):
                    raise Blocked(f'{label}：HTTP {r.status_code}，可能被暫時封鎖，請稍後再執行')
                if r.history and urlparse(r.url).path != urlparse(url).path:
                    raise Blocked(f'{label}：被導向 {r.url}，可能被暫時封鎖，請稍後再執行')
                if r.status_code < 500:
                    self.fail_streak = 0
                    return r
                reason = f'HTTP {r.status_code}'
            finally:
                self._last[host] = time.monotonic()
            if attempt < self.retries:
                time.sleep(self.delay * 5 * attempt)   # 間隔遞增：15、30 秒
        self.fail_streak += 1
        if self.fail_streak >= self.max_fail_streak:
            raise Blocked(f'{label}：連續 {self.fail_streak} 個項目抓取失敗（{reason}），'
                          '可能被暫時封鎖，請稍後再執行')
        raise FetchError(f'{label}：重試 {self.retries} 次仍失敗（{reason}）')

    def get_json(self, url, label):
        r = self.request('GET', url, label)
        if r.status_code != 200:
            raise FetchError(f'{label}：HTTP {r.status_code}')
        try:
            return r.json()
        except ValueError:
            raise Blocked(f'{label}：回傳非 JSON，可能被暫時封鎖，請稍後再執行') from None

    def get_html(self, url, label, encoding, method='GET', data=None):
        """回傳解碼後的 HTML；HTTP 404 回傳 None。"""
        r = self.request(method, url, label, data=data)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise FetchError(f'{label}：HTTP {r.status_code}')
        html = r.content.decode(encoding, errors='replace')
        if any(m in html for m in BLOCK_MARKERS):
            raise Blocked(f'{label}：網站回應查詢過於頻繁或拒絕存取，可能被暫時封鎖，請稍後再執行')
        return html
