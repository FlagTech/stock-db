"""Backward ETF price adjustment, gated by independently verified coverage.

Cash distributions use the previous trading close or an explicitly verified
official ex-dividend price basis; splits use new/old units.
This is a price adjustment series, not an investor cash-flow return series.
No database coverage or availability flags are changed by this module.
"""
import datetime as dt
import math


def _positive(value):
    return math.isfinite(value) and value > 0


def backward_prices(quotes, dividends, splits, *, event_coverage_verified=False, official_cash_bases=None):
    """Return (date, cumulative_factor, adjusted_close) through the last quote.

    Inputs are (ISO date, close/cash/new-old ratio) pairs. Quotes must already
    have verified trading-date coverage, with suspended dates removed. Preserve
    absent closes; refuse unknown cash-adjustment bases or simultaneous events.
    official_cash_bases maps event dates to independently verified official
    calculation bases. It never supplies or replaces a missing quoted close.
    """
    if not event_coverage_verified:
        raise ValueError('ETF event coverage has not been independently verified')
    prices = {}
    for day, close in quotes:
        dt.date.fromisoformat(day)
        if day in prices or (close is not None and not _positive(close)):
            raise ValueError('Duplicate date or missing/invalid ETF close')
        prices[day] = None if close is None else float(close)
    if not prices or all(value is None for value in prices.values()):
        raise ValueError('No ETF quotes')
    days = sorted(prices)
    events = {}
    for kind, items in [('cash', dividends), ('split', splits)]:
        for day, value in items:
            dt.date.fromisoformat(day)
            if day not in prices or day in events or not math.isfinite(value):
                raise ValueError('Unmatched, duplicate or simultaneous ETF event')
            if (kind == 'cash' and value < 0) or (kind == 'split' and value <= 0):
                raise ValueError('Invalid ETF event value')
            events[day] = kind, float(value)
    bases = dict(official_cash_bases or {})
    for day, basis in bases.items():
        if day not in events or events[day][0] != 'cash' or not _positive(basis):
            raise ValueError('Invalid or unmatched official cash basis')
    factor, out = 1.0, []
    for index in range(len(days) - 1, -1, -1):
        day = days[index]
        out.append((day, factor, None if prices[day] is None else prices[day] * factor))
        # An event affects earlier prices, never its own day's close.
        if day not in events or index == 0:
            continue
        kind, value = events[day]
        if kind == 'split':
            factor /= value
        else:
            previous_close = prices[days[index - 1]]
            basis = bases.get(day, previous_close)
            if basis is None:
                raise ValueError('Missing previous close for cash adjustment; do not infer')
            if previous_close is not None and not math.isclose(previous_close, basis, rel_tol=0, abs_tol=1e-6):
                raise ValueError('Official cash basis conflicts with observed close')
            if value >= basis:
                raise ValueError('Distribution is not below previous close')
            factor *= (basis - value) / basis
        if not _positive(factor):
            raise ValueError('Invalid cumulative ETF adjustment factor')
    return list(reversed(out))
