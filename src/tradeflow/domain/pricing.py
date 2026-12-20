"""Valuation functions. All values follow the book's sign convention (positive = asset)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from tradeflow.domain.curve import ZeroCurve
from tradeflow.domain.daycount import year_fraction
from tradeflow.domain.enums import CashflowType, DayCount
from tradeflow.domain.products import BondTerms, IrsTerms, side_sign
from tradeflow.domain.schedule import generate_schedule


@dataclass
class PricedCashflow:
    """Minimal view of a cashflow needed for valuation."""

    cf_type: CashflowType | str
    payment_date: date
    notional: float
    accrual_start: date | None = None
    accrual_end: date | None = None
    day_count_fraction: float | None = None
    rate: float | None = None
    spread: float = 0.0
    amount: float | None = None


def equity_market_value(side: str, quantity: float, price: float) -> float:
    return side_sign(side) * quantity * price


def bond_market_value(side: str, face: float, clean_price: float, accrued_pct: float) -> float:
    return side_sign(side) * face * (clean_price + accrued_pct) / 100.0


def bond_dirty_price_from_curve(terms: BondTerms, curve: ZeroCurve, as_of: date) -> float:
    """Theoretical dirty price per 100 face from discounted future coupons and redemption."""
    pv = 0.0
    for p in terms.periods():
        if p.payment_date > as_of:
            pv += terms.coupon_pct(p) * curve.discount_factor(p.payment_date)
    if terms.maturity_date > as_of:
        pv += terms.redemption * curve.discount_factor(terms.maturity_date)
    return pv


def bond_clean_price_from_curve(terms: BondTerms, curve: ZeroCurve, as_of: date) -> float:
    return bond_dirty_price_from_curve(terms, curve, as_of) - terms.accrued_pct(as_of)


def projected_amount(cf: PricedCashflow, curve: ZeroCurve, float_day_count: DayCount | str) -> float:
    """Known amount if fixed, otherwise forward-projected floating amount."""
    if cf.amount is not None:
        return cf.amount
    if cf.rate is not None and cf.day_count_fraction is not None:
        return cf.notional * (cf.rate + cf.spread) * cf.day_count_fraction
    if cf.accrual_start is None or cf.accrual_end is None:
        raise ValueError("cannot project a floating cashflow without accrual dates")
    fwd = curve.forward_rate(cf.accrual_start, cf.accrual_end, float_day_count)
    dcf = cf.day_count_fraction or year_fraction(cf.accrual_start, cf.accrual_end, float_day_count)
    return cf.notional * (fwd + cf.spread) * dcf


def cashflows_pv(
    cashflows: Iterable[PricedCashflow],
    curve: ZeroCurve,
    as_of: date,
    float_day_count: DayCount | str = DayCount.ACT_360,
) -> float:
    """Present value of every cashflow paid strictly after ``as_of``."""
    return sum(
        projected_amount(cf, curve, float_day_count) * curve.discount_factor(cf.payment_date)
        for cf in cashflows
        if cf.payment_date > as_of
    )


def irs_par_rate(terms: IrsTerms, curve: ZeroCurve) -> float:
    """Fixed rate that makes the swap worth zero (single-curve)."""
    cal = terms.calendar
    annuity = 0.0
    for p in generate_schedule(
        terms.start_date, terms.maturity_date, terms.fixed_frequency, cal, terms.business_day_convention
    ):
        tau = year_fraction(p.accrual_start, p.accrual_end, terms.fixed_day_count)
        annuity += tau * curve.discount_factor(p.payment_date)
    float_pv = 0.0
    for p in generate_schedule(
        terms.start_date, terms.maturity_date, terms.float_frequency, cal, terms.business_day_convention
    ):
        tau = year_fraction(p.accrual_start, p.accrual_end, terms.float_day_count)
        fwd = curve.forward_rate(p.accrual_start, p.accrual_end, terms.float_day_count)
        float_pv += (fwd + terms.float_spread) * tau * curve.discount_factor(p.payment_date)
    return float_pv / annuity


def irs_dv01(terms: IrsTerms, side: str, notional: float, curve: ZeroCurve, as_of: date) -> float:
    """PV change for a +1bp parallel shift of the zero curve (bump and reprice)."""
    from tradeflow.domain.products import irs_cashflows  # local import avoids a cycle

    flows = [
        PricedCashflow(
            cf_type=f.cf_type,
            payment_date=f.payment_date,
            notional=f.notional,
            accrual_start=f.accrual_start,
            accrual_end=f.accrual_end,
            day_count_fraction=f.day_count_fraction,
            rate=f.rate,
            spread=f.spread,
            amount=f.amount,
        )
        for f in irs_cashflows(terms, side, notional)
    ]
    bumped = ZeroCurve(curve.as_of, list(curve.tenors), [r + 0.0001 for r in curve.zero_rates])
    base = cashflows_pv(flows, curve, as_of, terms.float_day_count)
    return cashflows_pv(flows, bumped, as_of, terms.float_day_count) - base


__all__ = [
    "PricedCashflow",
    "bond_clean_price_from_curve",
    "bond_dirty_price_from_curve",
    "bond_market_value",
    "cashflows_pv",
    "equity_market_value",
    "irs_dv01",
    "irs_par_rate",
    "projected_amount",
    "side_sign",
]
