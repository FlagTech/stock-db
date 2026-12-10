"""Derive close/NAV premiums only for an exact date and confirmed currency match."""
import math


def premiums(navs, quotes, foreign_currencies):
    """Input NAVs: (code, market, date, NAV, currency); quotes: (..., close).

    TPEx's official ETF export notes identify sixth-character K/C securities as
    foreign-currency trading classes. Those classes require an explicit official
    currency mapping. Other classes trade in TWD. This is a derived daily-close
    premium, not an exchange-published premium or an intraday estimate.
    """
    prices = {}
    for code, market, day, close in quotes:
        key = (code, market, day)
        if key in prices:
            raise ValueError('Duplicate quote key: '+str(key))
        if close is not None and (not math.isfinite(close) or close <= 0):
            raise ValueError('Invalid closing price: '+str(key))
        prices[key] = close
    result, missing = [], []
    seen = set()
    for code, market, day, nav, currency in navs:
        key = (code, market, day)
        nav_key = key + (currency,)
        if nav_key in seen:
            raise ValueError('Duplicate NAV key: '+str(nav_key))
        seen.add(nav_key)
        if not math.isfinite(nav) or nav <= 0:
            raise ValueError('Invalid NAV: '+str(nav_key))
        foreign = len(code) == 6 and code[-1] in ('K', 'C')
        trade_currency = foreign_currencies.get((code, market)) if foreign else 'TWD'
        if trade_currency is None:
            missing.append((*key, currency, '交易幣別尚未獨立確認'))
        elif trade_currency != currency:
            missing.append((*key, currency, '交易幣別與淨值幣別不同'))
        elif prices.get(key) is None:
            missing.append((*key, currency, '無當日有值收盤價；未沿用前次價格'))
        else:
            close = prices[key]
            result.append((*key, close, nav, currency, (close/nav-1)*100))
    return result, missing
