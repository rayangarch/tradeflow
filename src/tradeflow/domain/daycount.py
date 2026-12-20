"""Day count conventions (year fractions)."""

from __future__ import annotations

import calendar
from datetime import date

from tradeflow.domain.enums import DayCount


def _days_in_year(year: int) -> int:
    return 366 if calendar.isleap(year) else 365


def year_fraction(
    start: date,
    end: date,
    convention: DayCount | str,
    *,
    period_start: date | None = None,
    period_end: date | None = None,
    frequency: int | None = None,
) -> float:
    """Return the accrual fraction between ``start`` and ``end``.

    ``period_start``, ``period_end`` and ``frequency`` (payments per year) are only needed for
    ACT/ACT-ICMA, where the fraction is expressed relative to the reference coupon period.
    """
    convention = DayCount(convention)
    if end < start:
        return -year_fraction(
            end,
            start,
            convention,
            period_start=period_start,
            period_end=period_end,
            frequency=frequency,
        )
    days = (end - start).days

    if convention == DayCount.ACT_360:
        return days / 360.0
    if convention == DayCount.ACT_365F:
        return days / 365.0
    if convention == DayCount.THIRTY_360:
        # 30/360 US (Bond Basis)
        d1, d2 = start.day, end.day
        if d1 == 31:
            d1 = 30
        if d2 == 31 and d1 == 30:
            d2 = 30
        return (360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)) / 360.0
    if convention == DayCount.THIRTY_E_360:
        d1, d2 = min(start.day, 30), min(end.day, 30)
        return (360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)) / 360.0
    if convention == DayCount.ACT_ACT_ISDA:
        if start.year == end.year:
            return days / _days_in_year(start.year)
        fraction = (date(start.year + 1, 1, 1) - start).days / _days_in_year(start.year)
        fraction += end.year - start.year - 1
        fraction += (end - date(end.year, 1, 1)).days / _days_in_year(end.year)
        return fraction
    if convention == DayCount.ACT_ACT_ICMA:
        if period_start is None or period_end is None or not frequency:
            raise ValueError("ACT/ACT-ICMA requires period_start, period_end and frequency")
        period_days = (period_end - period_start).days
        return days / (frequency * period_days)
    raise ValueError(f"Unsupported day count {convention}")
