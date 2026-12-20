from datetime import date

import pytest

from tradeflow.domain.calendar import TARGET, WEEKENDS_ONLY, calendar_for_currency, easter_sunday
from tradeflow.domain.daycount import year_fraction
from tradeflow.domain.enums import BusinessDayConvention as BDC
from tradeflow.domain.enums import DayCount, Frequency
from tradeflow.domain.schedule import add_months, generate_schedule


class TestDayCount:
    def test_act_360_and_365f(self):
        assert year_fraction(date(2026, 1, 1), date(2026, 7, 1), DayCount.ACT_360) == pytest.approx(181 / 360)
        assert year_fraction(date(2026, 1, 1), date(2026, 7, 1), DayCount.ACT_365F) == pytest.approx(
            181 / 365
        )

    def test_30_360_end_of_month_rules(self):
        assert year_fraction(date(2026, 1, 31), date(2026, 3, 31), DayCount.THIRTY_360) == pytest.approx(
            60 / 360
        )
        assert year_fraction(date(2026, 1, 30), date(2026, 3, 31), DayCount.THIRTY_360) == pytest.approx(
            60 / 360
        )
        assert year_fraction(date(2026, 1, 15), date(2026, 3, 31), DayCount.THIRTY_360) == pytest.approx(
            76 / 360
        )
        assert year_fraction(date(2026, 1, 15), date(2026, 3, 31), DayCount.THIRTY_E_360) == pytest.approx(
            75 / 360
        )

    def test_act_act_isda_across_leap_year(self):
        yf = year_fraction(date(2027, 7, 1), date(2028, 7, 1), DayCount.ACT_ACT_ISDA)
        assert yf == pytest.approx(184 / 365 + 182 / 366)

    def test_act_act_icma_full_period_is_one_over_frequency(self):
        yf = year_fraction(
            date(2026, 3, 31),
            date(2026, 9, 30),
            DayCount.ACT_ACT_ICMA,
            period_start=date(2026, 3, 31),
            period_end=date(2026, 9, 30),
            frequency=2,
        )
        assert yf == pytest.approx(0.5)

    def test_icma_requires_period(self):
        with pytest.raises(ValueError):
            year_fraction(date(2026, 1, 1), date(2026, 2, 1), DayCount.ACT_ACT_ICMA)

    def test_negative_interval(self):
        assert year_fraction(date(2026, 7, 1), date(2026, 1, 1), "ACT/360") == pytest.approx(-181 / 360)


class TestCalendar:
    @pytest.mark.parametrize(
        "year,expected", [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5))]
    )
    def test_easter(self, year, expected):
        assert easter_sunday(year) == expected

    def test_target_holidays(self):
        for d in (date(2026, 1, 1), date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 1), date(2026, 12, 25)):
            assert not TARGET.is_business_day(d)
        assert TARGET.is_business_day(date(2026, 4, 7))
        assert WEEKENDS_ONLY.is_business_day(date(2026, 12, 25))

    def test_adjustments(self):
        sunday_month_end = date(2026, 5, 31)
        assert TARGET.adjust(sunday_month_end, BDC.FOLLOWING) == date(2026, 6, 1)
        assert TARGET.adjust(sunday_month_end, BDC.MODIFIED_FOLLOWING) == date(2026, 5, 29)
        assert TARGET.adjust(sunday_month_end, BDC.PRECEDING) == date(2026, 5, 29)
        assert TARGET.adjust(sunday_month_end, BDC.UNADJUSTED) == sunday_month_end

    def test_add_business_days_skips_holidays(self):
        assert TARGET.add_business_days(date(2026, 4, 2), 1) == date(2026, 4, 7)  # Easter
        assert TARGET.add_business_days(date(2026, 12, 23), 2) == date(2026, 12, 28)
        assert TARGET.previous_business_day(date(2026, 1, 2)) == date(2025, 12, 31)

    def test_calendar_for_currency(self):
        assert calendar_for_currency("eur") is TARGET
        assert calendar_for_currency("USD") is WEEKENDS_ONLY


class TestSchedule:
    def test_add_months_clamps_and_eom(self):
        assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
        assert add_months(date(2026, 9, 30), -6) == date(2026, 3, 30)
        assert add_months(date(2026, 9, 30), -6, eom=True) == date(2026, 3, 31)
        assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)

    def test_regular_annual_schedule(self):
        periods = generate_schedule(date(2026, 6, 9), date(2031, 6, 9), Frequency.ANNUAL, TARGET)
        assert len(periods) == 5
        assert not any(p.is_stub for p in periods)
        assert periods[0].accrual_start == date(2026, 6, 9)
        for prev, nxt in zip(periods, periods[1:], strict=False):
            assert prev.accrual_end == nxt.accrual_start

    def test_short_front_stub(self):
        periods = generate_schedule(date(2026, 8, 1), date(2028, 6, 9), Frequency.SEMI_ANNUAL, TARGET)
        assert periods[0].is_stub
        assert periods[0].unadjusted_end == date(2026, 12, 9)
        assert len(periods) == 4

    def test_payment_dates_are_business_days(self):
        for p in generate_schedule(date(2026, 1, 31), date(2036, 1, 31), Frequency.QUARTERLY, TARGET):
            assert TARGET.is_business_day(p.payment_date)

    def test_bond_convention_unadjusted_accrual(self):
        periods = generate_schedule(
            date(2023, 9, 30),
            date(2028, 9, 30),
            Frequency.SEMI_ANNUAL,
            TARGET,
            BDC.FOLLOWING,
            adjust_accrual=False,
        )
        assert [p.unadjusted_end for p in periods[:3]] == [
            date(2024, 3, 31),
            date(2024, 9, 30),
            date(2025, 3, 31),
        ]
        assert periods[0].payment_date == date(2024, 4, 2)  # 31/03/2024 is Easter Sunday, 01/04 Easter Monday

    def test_invalid_schedule(self):
        with pytest.raises(ValueError):
            generate_schedule(date(2026, 1, 1), date(2025, 1, 1), Frequency.ANNUAL, TARGET)
