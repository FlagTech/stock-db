"""Compare distribution records without confusing delisting with missing data."""
from datetime import date
import math


def classify_distribution(code, day, amount, reference_amount, *,
                          termination_date=None, otc_amount=None):
    """Classify one event using explicit official evidence supplied by caller.

    termination_date must come from an official notice, never the last observed
    quote. otc_amount means an independently classified OTC source matched the
    same code and date. No currency conversion or payout replacement is done.
    """
    date.fromisoformat(day)
    for value in (amount, reference_amount, otc_amount):
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError('Invalid event audit amount')
    if termination_date is not None:
        date.fromisoformat(termination_date)
        if day >= termination_date:
            return '終止上市後不適用'
    if reference_amount is None:
        if amount is not None and otc_amount is not None and abs(amount-otc_amount) <= 1e-6:
            return '市場不適用已核對'
        return '缺少官方計算紀錄'
    if amount is None:
        return '缺少配息紀錄'
    return '日期金額相符' if abs(amount-reference_amount) <= 1e-6 else '金額差異待查'
