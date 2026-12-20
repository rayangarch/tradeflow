from datetime import date

import pytest
from sqlalchemy import select

from conftest import bond, equity, irs
from tradeflow.db.models import CashMovement, Fixing
from tradeflow.domain.enums import CashflowStatus, TradeStatus
from tradeflow.schemas import FixingIn, InstrumentIn
from tradeflow.services import confirmation_service as cs
from tradeflow.services import lifecycle_service as lc
from tradeflow.services import market_data_service as md
from tradeflow.services import reference_service as ref
from tradeflow.services import trade_service as ts


def confirmed(session, payload):
    t = ts.capture_trade(session, payload)
    ts.validate(session, t.trade_ref)
    cs.send_confirmation(session, t.trade_ref)
    cs.manual_confirm(session, t.trade_ref, "affirmed")
    return t


def movements(session, trade):
    return list(session.scalars(select(CashMovement).where(CashMovement.trade_id == trade.id)))


def test_settlement_of_confirmed_trade(session):
    t = confirmed(session, equity())
    assert lc.run_eod(session, date(2026, 6, 2)).settled == []
    report = lc.run_eod(session, date(2026, 6, 3))
    assert report.settled == [t.trade_ref]
    assert t.status == TradeStatus.SETTLED
    [mv] = movements(session, t)
    assert mv.amount == pytest.approx(-1_000 * 56.6) and mv.movement_type == "SETTLEMENT"


def test_unconfirmed_trade_breaks_once(session):
    t = ts.capture_trade(session, equity())
    first = lc.run_eod(session, date(2026, 6, 3))
    second = lc.run_eod(session, date(2026, 6, 4))
    assert len(first.new_exceptions) == 1 and second.new_exceptions == []
    assert t.status == TradeStatus.PENDING
    [exc] = lc.list_exceptions(session)
    assert exc.category == "UNCONFIRMED_AT_SETTLEMENT"
    lc.resolve_exception(session, exc.id, "chased counterparty")
    assert lc.list_exceptions(session) == []
    assert len(lc.list_exceptions(session, resolved=True)) == 1


def test_swap_fixings_and_payments(session):
    t = confirmed(session, irs())
    reports = lc.run_eod_range(session, date(2026, 6, 5), date(2026, 12, 18))
    assert sum(len(r.settled) for r in reports) == 1  # effective date
    floats = sorted((cf for cf in t.cashflows if cf.cf_type == "FLOAT"), key=lambda c: c.payment_date)
    first, second = floats[0], floats[1]
    assert first.status == CashflowStatus.PAID
    assert first.rate == md.get_fixing(session, "EURIBOR-6M", first.fixing_date)
    assert first.amount == pytest.approx(10_000_000 * first.rate * first.day_count_fraction)
    assert second.status == CashflowStatus.FIXED  # fixed on 2026-12-07, paid in June 2027
    assert all(cf.status == CashflowStatus.FIXED for cf in t.cashflows if cf.cf_type == "FIXED")
    [mv] = movements(session, t)
    assert mv.amount == pytest.approx(first.amount) and mv.movement_type == "SWAP_PAYMENT"
    assert [e.event_type for e in t.events].count("FIXING") == 2
    assert [e.event_type for e in t.events].count("COUPON") == 1


def test_missing_fixing_then_late_fixing(session):
    t = confirmed(session, irs())
    fixing_date = date(2026, 6, 5)
    session.query(Fixing).filter(Fixing.fixing_date == fixing_date).delete()
    report = lc.run_eod(session, date(2026, 6, 5))
    assert report.fixings_applied == 0
    assert "No EURIBOR-6M fixing for 2026-06-05" in report.new_exceptions[0]
    assert lc.run_eod(session, date(2026, 6, 8)).new_exceptions == []  # de-duplicated

    md.upsert_fixing(session, FixingIn(index_name="EURIBOR-6M", fixing_date=fixing_date, value=0.0231))
    assert lc.run_eod(session, date(2026, 6, 9)).fixings_applied == 1
    first = min((cf for cf in t.cashflows if cf.cf_type == "FLOAT"), key=lambda c: c.payment_date)
    assert first.rate == 0.0231


def test_bond_coupon_redemption_and_maturity(session):
    ref.create_instrument(
        session,
        InstrumentIn(
            instrument_type="BOND",
            symbol="SHORT-3-2026",
            currency="EUR",
            coupon_rate=0.03,
            issue_date=date(2025, 9, 30),
            maturity_date=date(2026, 9, 30),
            coupon_frequency="ANNUAL",
            day_count="ACT/ACT-ICMA",
        ),
    )
    t = confirmed(session, bond(symbol="SHORT-3-2026", price=100.1))
    reports = lc.run_eod_range(session, date(2026, 6, 3), date(2026, 10, 2))
    assert t.status == TradeStatus.MATURED
    assert sum(len(r.matured) for r in reports) == 1
    by_type = {m.movement_type: m.amount for m in movements(session, t)}
    assert by_type["COUPON"] == pytest.approx(30_000)
    assert by_type["PRINCIPAL"] == pytest.approx(1_000_000)
    assert by_type["SETTLEMENT"] == pytest.approx(-1_000_000 * (100.1 + t.accrued_interest) / 100)


def test_cancelled_trades_are_ignored(session):
    t = confirmed(session, irs())
    ts.cancel(session, t.trade_ref, "error")
    report = lc.run_eod(session, date(2026, 6, 9))
    assert report.settled == [] and report.fixings_applied == 0


def test_eod_is_idempotent(session):
    confirmed(session, equity())
    confirmed(session, irs())
    lc.run_eod_range(session, date(2026, 6, 1), date(2026, 12, 18))
    count = session.query(CashMovement).count()
    rerun = lc.run_eod(session, date(2026, 12, 18))
    assert (rerun.fixings_applied, rerun.payments_processed, rerun.settled) == (0, 0, [])
    assert session.query(CashMovement).count() == count
