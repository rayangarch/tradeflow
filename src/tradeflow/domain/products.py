"""Product economics and cashflow generation.

Sign convention used everywhere in TradeFlow: **a positive amount is cash received by the book,
a negative amount is cash paid by the book.** Notionals stored on cashflows are therefore signed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from tradeflow.domain.calendar import HolidayCalendar, calendar_for_currency
from tradeflow.domain.daycount import year_fraction
from tradeflow.domain.enums import (
    BusinessDayConvention,
    CashflowStatus,
    CashflowType,
    DayCount,
    Frequency,
    Side,
)
from tradeflow.domain.schedule import SchedulePeriod, add_months, generate_schedule, is_month_end


def side_sign(side: Side | str) -> int:
    """+1 when the book is long the instrument (BUY / PAY_FIXED is long the floating leg)."""
    return 1 if Side(side) in (Side.BUY, Side.PAY_FIXED) else -1


@dataclass(frozen=True)
class BondTerms:
    coupon_rate: float  # decimal, 0.035 = 3.5%
    issue_date: date
    maturity_date: date
    frequency: Frequency = Frequency.ANNUAL
    day_count: DayCount = DayCount.ACT_ACT_ICMA
    currency: str = "EUR"
    redemption: float = 100.0  # % of face

    @property
    def calendar(self) -> HolidayCalendar:
        return calendar_for_currency(self.currency)

    def periods(self) -> list[SchedulePeriod]:
        return generate_schedule(
            self.issue_date,
            self.maturity_date,
            self.frequency,
            self.calendar,
            BusinessDayConvention.FOLLOWING,
            adjust_accrual=False,
        )

    def _fraction(self, start: date, end: date, period: SchedulePeriod) -> float:
        ref_start = period.unadjusted_start
        if period.is_stub:
            ref_start = add_months(
                period.unadjusted_end, -self.frequency.months, eom=is_month_end(self.maturity_date)
            )
        return year_fraction(
            start,
            end,
            self.day_count,
            period_start=ref_start,
            period_end=period.unadjusted_end,
            frequency=self.frequency.per_year,
        )

    def accrued_pct(self, d: date) -> float:
        """Accrued interest at ``d`` in price points (per 100 of face)."""
        for p in self.periods():
            if p.accrual_start <= d < p.accrual_end:
                return 100.0 * self.coupon_rate * self._fraction(p.accrual_start, d, p)
        return 0.0

    def coupon_pct(self, period: SchedulePeriod) -> float:
        return 100.0 * self.coupon_rate * self._fraction(period.accrual_start, period.accrual_end, period)


@dataclass(frozen=True)
class IrsTerms:
    start_date: date
    maturity_date: date
    fixed_rate: float
    float_index: str = "EURIBOR-6M"
    float_spread: float = 0.0
    fixed_frequency: Frequency = Frequency.ANNUAL
    float_frequency: Frequency = Frequency.SEMI_ANNUAL
    fixed_day_count: DayCount = DayCount.THIRTY_360
    float_day_count: DayCount = DayCount.ACT_360
    currency: str = "EUR"
    fixing_lag_days: int = 2
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING

    @property
    def calendar(self) -> HolidayCalendar:
        return calendar_for_currency(self.currency)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["start_date"] = self.start_date.isoformat()
        d["maturity_date"] = self.maturity_date.isoformat()
        return {k: (v.value if hasattr(v, "value") else v) for k, v in d.items()}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> IrsTerms:
        data = dict(d)
        for key in ("start_date", "maturity_date"):
            if isinstance(data[key], str):
                data[key] = date.fromisoformat(data[key])
        for key, enum in (
            ("fixed_frequency", Frequency),
            ("float_frequency", Frequency),
            ("fixed_day_count", DayCount),
            ("float_day_count", DayCount),
            ("business_day_convention", BusinessDayConvention),
        ):
            if key in data:
                data[key] = enum(data[key])
        return cls(**data)


@dataclass
class CashflowSpec:
    """A generated cashflow, before persistence."""

    cf_type: CashflowType
    accrual_start: date | None
    accrual_end: date | None
    payment_date: date
    notional: float  # signed
    currency: str
    day_count_fraction: float | None = None
    rate: float | None = None
    spread: float = 0.0
    fixing_date: date | None = None
    index_name: str | None = None
    amount: float | None = None
    status: CashflowStatus = CashflowStatus.FIXED


def bond_cashflows(
    terms: BondTerms, side: Side | str, face: float, settlement_date: date
) -> list[CashflowSpec]:
    """Coupons and redemption the book is entitled to (or gives up, for a sale) after settlement."""
    notional = side_sign(side) * face
    flows: list[CashflowSpec] = []
    for p in terms.periods():
        if p.payment_date <= settlement_date:
            continue
        dcf = terms._fraction(p.accrual_start, p.accrual_end, p)
        flows.append(
            CashflowSpec(
                cf_type=CashflowType.COUPON,
                accrual_start=p.accrual_start,
                accrual_end=p.accrual_end,
                payment_date=p.payment_date,
                notional=notional,
                currency=terms.currency,
                day_count_fraction=dcf,
                rate=terms.coupon_rate,
                amount=notional * terms.coupon_rate * dcf,
            )
        )
    if terms.maturity_date > settlement_date:
        redemption_date = terms.calendar.adjust(terms.maturity_date, BusinessDayConvention.FOLLOWING)
        flows.append(
            CashflowSpec(
                cf_type=CashflowType.PRINCIPAL,
                accrual_start=None,
                accrual_end=None,
                payment_date=redemption_date,
                notional=notional,
                currency=terms.currency,
                amount=notional * terms.redemption / 100.0,
            )
        )
    return flows


def irs_cashflows(terms: IrsTerms, side: Side | str, notional: float) -> list[CashflowSpec]:
    """Fixed and floating leg cashflows. PAY_FIXED pays the fixed leg and receives the float leg."""
    sign = side_sign(side)  # +1 for PAY_FIXED
    cal = terms.calendar
    flows: list[CashflowSpec] = []

    for p in generate_schedule(
        terms.start_date, terms.maturity_date, terms.fixed_frequency, cal, terms.business_day_convention
    ):
        dcf = year_fraction(p.accrual_start, p.accrual_end, terms.fixed_day_count)
        n = -sign * notional
        flows.append(
            CashflowSpec(
                cf_type=CashflowType.FIXED,
                accrual_start=p.accrual_start,
                accrual_end=p.accrual_end,
                payment_date=p.payment_date,
                notional=n,
                currency=terms.currency,
                day_count_fraction=dcf,
                rate=terms.fixed_rate,
                amount=n * terms.fixed_rate * dcf,
            )
        )

    for p in generate_schedule(
        terms.start_date, terms.maturity_date, terms.float_frequency, cal, terms.business_day_convention
    ):
        dcf = year_fraction(p.accrual_start, p.accrual_end, terms.float_day_count)
        flows.append(
            CashflowSpec(
                cf_type=CashflowType.FLOAT,
                accrual_start=p.accrual_start,
                accrual_end=p.accrual_end,
                payment_date=p.payment_date,
                notional=sign * notional,
                currency=terms.currency,
                day_count_fraction=dcf,
                rate=None,
                spread=terms.float_spread,
                fixing_date=cal.add_business_days(p.accrual_start, -terms.fixing_lag_days),
                index_name=terms.float_index,
                amount=None,
                status=CashflowStatus.PROJECTED,
            )
        )
    flows.sort(key=lambda f: (f.payment_date, f.cf_type))
    return flows


def float_amount(notional: float, fixing: float, spread: float, dcf: float) -> float:
    return notional * (fixing + spread) * dcf
