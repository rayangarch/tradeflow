"""Coupon / accrual schedule generation.

Schedules are generated *backwards* from maturity (market standard), producing a short front
stub when the period between start and maturity is not a whole number of periods. Each date is
computed from the maturity anchor (``maturity - k * months``) rather than iteratively, so that
dates do not drift, and the end-of-month rule applies when maturity is the last day of a month
(30 September -> 31 March -> 30 September).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

from tradeflow.domain.calendar import HolidayCalendar
from tradeflow.domain.enums import BusinessDayConvention, Frequency


def is_month_end(d: date) -> bool:
    return d.day == calendar.monthrange(d.year, d.month)[1]


def add_months(d: date, months: int, *, eom: bool = False) -> date:
    """Shift by whole months, clamping the day. With ``eom=True`` a month-end date stays month-end."""
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    day = last_day if eom and is_month_end(d) else min(d.day, last_day)
    return date(year, month, day)


@dataclass(frozen=True)
class SchedulePeriod:
    unadjusted_start: date
    unadjusted_end: date
    accrual_start: date
    accrual_end: date
    payment_date: date
    is_stub: bool = False


def generate_schedule(
    start: date,
    maturity: date,
    frequency: Frequency | str,
    cal: HolidayCalendar,
    convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING,
    *,
    adjust_accrual: bool = True,
) -> list[SchedulePeriod]:
    """Build the list of periods between ``start`` and ``maturity``.

    ``adjust_accrual=True`` is the swap convention (accrual dates are business-day adjusted).
    ``adjust_accrual=False`` is the bond convention (accrue on unadjusted dates, pay on the
    adjusted date).
    """
    if maturity <= start:
        raise ValueError("maturity must be after start")
    frequency = Frequency(frequency)
    eom = is_month_end(maturity)  # end-of-month rule: a month-end maturity gives month-end dates

    unadjusted: list[date] = [maturity]
    k = 1
    while True:
        d = add_months(maturity, -k * frequency.months, eom=eom)
        if d <= start:
            break
        unadjusted.append(d)
        k += 1
    unadjusted.append(start)
    unadjusted.reverse()

    regular_length = frequency.months
    periods: list[SchedulePeriod] = []
    for i, (u_start, u_end) in enumerate(zip(unadjusted[:-1], unadjusted[1:], strict=True)):
        is_stub = i == 0 and add_months(u_end, -regular_length, eom=eom) != u_start
        if adjust_accrual:
            a_start = start if i == 0 else cal.adjust(u_start, convention)
            a_end = cal.adjust(u_end, convention)
        else:
            a_start, a_end = u_start, u_end
        periods.append(
            SchedulePeriod(
                unadjusted_start=u_start,
                unadjusted_end=u_end,
                accrual_start=a_start,
                accrual_end=a_end,
                payment_date=cal.adjust(u_end, convention),
                is_stub=is_stub,
            )
        )
    return periods
