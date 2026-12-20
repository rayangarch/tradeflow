"""Holiday calendars and business-day adjustment.

Two calendars are provided:

* ``TARGET``: the Eurosystem settlement calendar (weekends, New Year's Day, Good Friday,
  Easter Monday, Labour Day, Christmas Day and 26 December).
* ``WEEKENDS_ONLY``: Saturdays and Sundays only. Used as a documented simplification
  for currencies without a dedicated calendar.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

from tradeflow.domain.enums import BusinessDayConvention


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian / Meeus-Jones-Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


class HolidayCalendar:
    name: str = "WEEKENDS_ONLY"

    def holidays(self, year: int) -> frozenset[date]:
        return frozenset()

    def is_business_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays(d.year)

    # ---- adjustment -------------------------------------------------------------------
    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention == BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if convention == BusinessDayConvention.FOLLOWING:
            return self._roll(d, +1)
        if convention == BusinessDayConvention.PRECEDING:
            return self._roll(d, -1)
        if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
            following = self._roll(d, +1)
            return following if following.month == d.month else self._roll(d, -1)
        raise ValueError(f"Unsupported convention {convention}")

    def _roll(self, d: date, step: int) -> date:
        while not self.is_business_day(d):
            d += timedelta(days=step)
        return d

    def add_business_days(self, d: date, n: int) -> date:
        step = 1 if n >= 0 else -1
        remaining = abs(n)
        while remaining:
            d += timedelta(days=step)
            if self.is_business_day(d):
                remaining -= 1
        return d

    def previous_business_day(self, d: date) -> date:
        return self.add_business_days(d, -1)


class TargetCalendar(HolidayCalendar):
    name = "TARGET"

    @lru_cache(maxsize=256)  # noqa: B019 - calendars are module-level singletons
    def holidays(self, year: int) -> frozenset[date]:
        easter = easter_sunday(year)
        return frozenset(
            {
                date(year, 1, 1),
                easter - timedelta(days=2),  # Good Friday
                easter + timedelta(days=1),  # Easter Monday
                date(year, 5, 1),
                date(year, 12, 25),
                date(year, 12, 26),
            }
        )


WEEKENDS_ONLY = HolidayCalendar()
TARGET = TargetCalendar()

_BY_CURRENCY = {"EUR": TARGET}
_BY_NAME = {"TARGET": TARGET, "WEEKENDS_ONLY": WEEKENDS_ONLY}


def calendar_for_currency(currency: str) -> HolidayCalendar:
    return _BY_CURRENCY.get(currency.upper(), WEEKENDS_ONLY)


def calendar_by_name(name: str) -> HolidayCalendar:
    try:
        return _BY_NAME[name.upper()]
    except KeyError as exc:
        raise ValueError(f"Unknown calendar {name!r}") from exc
