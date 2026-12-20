from datetime import date

import pytest

from tradeflow.domain.calendar import TARGET
from tradeflow.domain.curve import ZeroCurve
from tradeflow.domain.enums import CashflowStatus, CashflowType, DayCount, Frequency
from tradeflow.domain.pricing import (
    PricedCashflow,
    bond_clean_price_from_curve,
    bond_dirty_price_from_curve,
    cashflows_pv,
    irs_dv01,
    irs_par_rate,
)
from tradeflow.domain.products import BondTerms, IrsTerms, bond_cashflows, irs_cashflows

VRDN = BondTerms(0.0425, date(2023, 9, 30), date(2028, 9, 30), Frequency.SEMI_ANNUAL, DayCount.ACT_ACT_ICMA)
AS_OF = date(2026, 6, 5)


def priced(flows):
    return [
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
        for f in flows
    ]


class TestBond:
    def test_accrued_interest_icma(self):
        # 31/03/2026 -> 05/06/2026 = 66 days in a 183-day period, semi-annual 4.25%
        assert VRDN.accrued_pct(AS_OF) == pytest.approx(100 * 0.0425 / 2 * 66 / 183)
        assert VRDN.accrued_pct(date(2026, 3, 31)) == 0.0

    def test_full_coupon_is_half_the_rate(self):
        for p in VRDN.periods():
            assert VRDN.coupon_pct(p) == pytest.approx(2.125)

    def test_cashflows_after_settlement_only(self):
        flows = bond_cashflows(VRDN, "BUY", 1_000_000, settlement_date=AS_OF)
        coupons = [f for f in flows if f.cf_type == CashflowType.COUPON]
        assert coupons[0].payment_date == date(2026, 9, 30)
        assert len(coupons) == 5
        assert coupons[0].amount == pytest.approx(21_250)
        assert flows[-1].cf_type == CashflowType.PRINCIPAL and flows[-1].amount == pytest.approx(1_000_000)

    def test_sell_flows_are_negative(self):
        flows = bond_cashflows(VRDN, "SELL", 1_000_000, settlement_date=AS_OF)
        assert all(f.amount < 0 for f in flows)

    def test_flat_curve_pricing(self):
        curve = ZeroCurve.flat(AS_OF, 0.0)
        dirty = bond_dirty_price_from_curve(VRDN, curve, AS_OF)
        assert dirty == pytest.approx(100 + 5 * 2.125)
        clean = bond_clean_price_from_curve(VRDN, curve, AS_OF)
        assert clean == pytest.approx(dirty - VRDN.accrued_pct(AS_OF))


class TestCurve:
    def test_interpolation_and_extrapolation(self):
        c = ZeroCurve.from_points(AS_OF, {"1": 0.02, "5": 0.03})
        assert c.zero_rate(0.5) == 0.02
        assert c.zero_rate(3) == pytest.approx(0.025)
        assert c.zero_rate(10) == 0.03

    def test_discount_factor_and_forward(self):
        c = ZeroCurve.flat(AS_OF, 0.03)
        assert c.discount_factor(AS_OF) == 1.0
        start, end = date(2027, 6, 7), date(2027, 12, 7)
        fwd = c.forward_rate(start, end, DayCount.ACT_365F)
        tau = (end - start).days / 365
        assert (1 + fwd * tau) == pytest.approx(c.discount_factor(start) / c.discount_factor(end))

    def test_bad_curve(self):
        with pytest.raises(ValueError):
            ZeroCurve(AS_OF, [], [])


class TestSwap:
    terms = IrsTerms(start_date=date(2026, 6, 9), maturity_date=date(2031, 6, 9), fixed_rate=0.029)

    def test_legs_and_signs(self):
        flows = irs_cashflows(self.terms, "PAY_FIXED", 10_000_000)
        fixed = [f for f in flows if f.cf_type == CashflowType.FIXED]
        floating = [f for f in flows if f.cf_type == CashflowType.FLOAT]
        assert len(fixed) == 5 and len(floating) == 10
        assert all(f.amount < 0 for f in fixed)
        assert all(f.notional > 0 and f.amount is None for f in floating)
        assert all(f.status == CashflowStatus.PROJECTED for f in floating)

    def test_fixing_dates_two_business_days_before_start(self):
        for f in irs_cashflows(self.terms, "RECEIVE_FIXED", 1):
            if f.cf_type == CashflowType.FLOAT:
                assert TARGET.add_business_days(f.fixing_date, 2) == f.accrual_start

    def test_par_rate_gives_zero_pv(self):
        curve = ZeroCurve.from_points(AS_OF, {"0.5": 0.021, "2": 0.0225, "5": 0.0245, "10": 0.027})
        par = irs_par_rate(self.terms, curve)
        at_par = IrsTerms(
            start_date=self.terms.start_date, maturity_date=self.terms.maturity_date, fixed_rate=par
        )
        pv = cashflows_pv(priced(irs_cashflows(at_par, "PAY_FIXED", 10_000_000)), curve, AS_OF)
        assert abs(pv) < 1e-4

    def test_payer_gains_when_rates_rise(self):
        curve = ZeroCurve.flat(AS_OF, 0.025)
        assert irs_dv01(self.terms, "PAY_FIXED", 10_000_000, curve, AS_OF) > 0
        assert irs_dv01(self.terms, "RECEIVE_FIXED", 10_000_000, curve, AS_OF) < 0
        # 5y swap, 10m notional: DV01 close to notional * annuity * 1bp
        assert irs_dv01(self.terms, "PAY_FIXED", 10_000_000, curve, AS_OF) == pytest.approx(4_600, rel=0.05)

    def test_terms_roundtrip(self):
        assert IrsTerms.from_dict(self.terms.to_dict()) == self.terms
