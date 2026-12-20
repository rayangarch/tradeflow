from datetime import date
from types import SimpleNamespace

import pytest

from conftest import bond, equity, irs
from tradeflow.domain.pricing import irs_par_rate
from tradeflow.services import market_data_service as md
from tradeflow.services import pnl_service as pnl
from tradeflow.services import reference_service as ref
from tradeflow.services import trade_service as ts

AS_OF = date(2026, 12, 18)


def fake(side, qty, px):
    return SimpleNamespace(side=side, quantity=qty, price=px)


class TestAverageCost:
    def test_accumulate_reduce_flip(self):
        trades = [fake("BUY", 100, 10), fake("BUY", 100, 20)]
        assert pnl._average_cost(trades, 1) == (200, 15, 0)
        trades.append(fake("SELL", 150, 25))
        assert pnl._average_cost(trades, 1) == (50, 15, 1500)
        trades.append(fake("SELL", 100, 30))
        assert pnl._average_cost(trades, 1) == (-50, 30, 2250)

    def test_short_then_cover(self):
        qty, avg, realized = pnl._average_cost([fake("SELL", 10, 50), fake("BUY", 10, 40)], 1)
        assert (qty, avg, realized) == (0, 0, 100)


def by_instrument(rows):
    return {r.instrument: r for r in rows}


def test_equity_pnl_decomposition(session):
    ts.capture_trade(session, equity(quantity=10_000, price=56.6))
    ts.capture_trade(session, equity(side="SELL", quantity=4_000, price=51.65, trade_date=date(2026, 9, 15)))
    row = by_instrument(pnl.positions(session, AS_OF))["AURA"]
    px = md.last_price(session, ref.get_instrument(session, "AURA").id, AS_OF)
    assert row.quantity == 6_000 and row.avg_cost == pytest.approx(56.6)
    assert row.realized_pnl == pytest.approx(-4_000 * 4.95)
    assert row.unrealized_pnl == pytest.approx(6_000 * (px - 56.6), abs=0.01)
    assert row.total_pnl == pytest.approx(row.realized_pnl + row.unrealized_pnl, abs=0.02)
    assert row.carry_pnl == 0.0


def test_bond_pnl_identity(session):
    t = ts.capture_trade(session, bond(quantity=5_000_000))
    row = by_instrument(pnl.positions(session, AS_OF))["VRDN-4.25-2028"]
    terms = ref.bond_terms(t.instrument)
    clean = md.last_price(session, t.instrument.id, AS_OF)
    expected_mv = 5_000_000 * (clean + terms.accrued_pct(AS_OF)) / 100
    coupon = 5_000_000 * 0.0425 / 2  # paid 30/09/2026
    assert row.market_value == pytest.approx(expected_mv, abs=0.01)
    assert row.total_pnl == pytest.approx(expected_mv + ts.settlement_amount(t) + coupon, abs=0.02)
    assert row.unrealized_pnl == pytest.approx(5_000_000 * (clean - 101.55) / 100, abs=0.01)
    expected_carry = coupon + 5_000_000 * (terms.accrued_pct(AS_OF) - t.accrued_interest) / 100
    assert row.carry_pnl == pytest.approx(expected_carry, abs=0.05)


def test_swap_at_par_is_worth_zero_at_inception(session):
    trade_date = date(2026, 6, 5)
    curve = md.get_curve(session, "EUR", trade_date)
    probe = ts.capture_trade(session, irs())
    par = irs_par_rate(ts.irs_terms_of(probe), curve)
    ts.cancel(session, probe.trade_ref, "probe")
    ts.capture_trade(session, irs(fixed_rate=par))
    [row] = [r for r in pnl.positions(session, trade_date) if r.product_type == "IRS"]
    assert abs(row.market_value) < 1.0
    assert row.dv01 > 0


def test_cancelled_trades_excluded_and_book_filter(session):
    t = ts.capture_trade(session, equity())
    ts.capture_trade(session, bond())
    ts.cancel(session, t.trade_ref, "oops")
    assert [r.instrument for r in pnl.positions(session, AS_OF)] == ["VRDN-4.25-2028"]
    assert pnl.positions(session, AS_OF, "EQ-FLOW-PAR") == []


def test_trades_after_as_of_excluded(session):
    ts.capture_trade(session, equity(trade_date=date(2026, 9, 15)))
    assert pnl.positions(session, date(2026, 9, 14)) == []


def test_daily_pnl(session):
    ts.capture_trade(session, equity(quantity=10_000))
    report = pnl.pnl_report(session, AS_OF)
    prev = pnl.pnl_report(session, report.previous_date)
    assert report.previous_date == date(2026, 12, 17)
    assert report.daily_pnl["EUR"] == pytest.approx(report.total_pnl["EUR"] - prev.total_pnl["EUR"], abs=0.02)


def test_missing_market_data_warnings(empty_session):
    from tradeflow.seed import BOOKS, COUNTERPARTIES, INSTRUMENTS

    s = empty_session
    for c in COUNTERPARTIES:
        ref.create_counterparty(s, c)
    for b in BOOKS:
        ref.create_book(s, b)
    for i in INSTRUMENTS:
        ref.create_instrument(s, i)
    ts.capture_trade(s, equity())
    ts.capture_trade(s, bond())
    ts.capture_trade(s, irs())
    rows = by_instrument(pnl.positions(s, AS_OF))
    assert rows["AURA"].warnings and rows["AURA"].market_price == 56.6
    assert "no curve" in rows["VRDN-4.25-2028"].warnings[0]
    irs_row = next(r for r in rows.values() if r.product_type == "IRS")
    assert irs_row.market_value == 0 and "curve" in irs_row.warnings[0]
