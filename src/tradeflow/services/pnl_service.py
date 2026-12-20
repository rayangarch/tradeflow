"""Positions and P&L. Methodology: docs/pnl_methodology.md.

Key identity (trade-date, economic view, independent of operational status):

    Total P&L = Market value of what is still held + all cash exchanged so far
              = MV(as_of) + settlement considerations + cashflows paid on or before as_of

For equities and bonds the clean-price component is further split with the **average cost**
method into realized and unrealized P&L; for bonds the remainder is *carry* (coupons and accrued
interest). For swaps, realized = net coupons exchanged, unrealized = mark-to-market.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import Trade
from tradeflow.domain.calendar import calendar_for_currency
from tradeflow.domain.enums import CashflowStatus, ProductType, TradeStatus
from tradeflow.domain.pricing import PricedCashflow, bond_clean_price_from_curve, cashflows_pv, irs_dv01
from tradeflow.domain.products import side_sign
from tradeflow.services import market_data_service as md
from tradeflow.services import reference_service as ref
from tradeflow.services.trade_service import irs_terms_of, settlement_amount


@dataclass
class PositionRow:
    book: str
    product_type: str
    instrument: str
    currency: str
    quantity: float = 0.0
    avg_cost: float | None = None
    market_price: float | None = None
    market_value: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    carry_pnl: float = 0.0
    total_pnl: float = 0.0
    dv01: float | None = None
    trade_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class PnlReport:
    as_of: date
    previous_date: date
    book: str | None
    total_pnl: dict[str, float]
    daily_pnl: dict[str, float]
    positions: list[PositionRow]


def _trades(s: Session, as_of: date, book_code: str | None) -> list[Trade]:
    q = (
        select(Trade)
        .where(Trade.trade_date <= as_of, Trade.status != TradeStatus.CANCELLED.value)
        .order_by(Trade.trade_date, Trade.id)
    )
    if book_code:
        q = q.where(Trade.book_id == ref.get_book(s, book_code).id)
    return list(s.scalars(q))


def _paid_cash(trade: Trade, as_of: date) -> float:
    total = 0.0
    for cf in trade.cashflows:
        if cf.status == CashflowStatus.CANCELLED or cf.payment_date > as_of:
            continue
        if cf.amount is not None:
            total += cf.amount
        elif cf.rate is not None and cf.day_count_fraction is not None:
            total += cf.notional * (cf.rate + cf.spread) * cf.day_count_fraction
    return total


def _average_cost(trades: list[Trade], multiplier: float) -> tuple[float, float, float]:
    """Return (signed quantity, average cost, realized P&L) using the average cost method."""
    qty = avg = realized = 0.0
    for t in trades:
        q = side_sign(t.side) * t.quantity
        p = t.price or 0.0
        if qty == 0 or (qty > 0) == (q > 0):
            avg = (avg * abs(qty) + p * abs(q)) / (abs(qty) + abs(q))
            qty += q
            continue
        closing = min(abs(q), abs(qty))
        realized += closing * (p - avg) * (1 if qty > 0 else -1) * multiplier
        remaining = abs(q) - closing
        qty += q
        if abs(qty) < 1e-9:
            qty, avg = 0.0, 0.0
        elif remaining > 0:  # position flipped sign
            avg = p
    return qty, avg, realized


def _equity_position(s: Session, row: PositionRow, trades: list[Trade], as_of: date) -> None:
    inst = trades[0].instrument
    qty, avg, realized = _average_cost(trades, 1.0)
    px = md.last_price(s, inst.id, as_of)
    if px is None:
        px = trades[-1].price
        row.warnings.append("No market price: valued at last trade price")
    cash = sum(settlement_amount(t) for t in trades)
    row.quantity, row.avg_cost, row.market_price = qty, avg or None, px
    row.market_value = qty * px
    row.realized_pnl = realized
    row.unrealized_pnl = (px - avg) * qty
    row.total_pnl = row.market_value + cash
    row.carry_pnl = row.total_pnl - row.realized_pnl - row.unrealized_pnl


def _bond_position(s: Session, row: PositionRow, trades: list[Trade], as_of: date) -> None:
    inst = trades[0].instrument
    terms = ref.bond_terms(inst)
    qty, avg, realized = _average_cost(trades, 0.01)
    matured = terms.maturity_date <= as_of
    if matured:
        clean, accrued = terms.redemption, 0.0
        market_value = 0.0  # the redemption has been paid: it is in cash now
    else:
        clean = md.last_price(s, inst.id, as_of)
        if clean is None:
            curve = md.get_curve(s, inst.currency, as_of)
            if curve is not None:
                clean = bond_clean_price_from_curve(terms, curve, as_of)
                row.warnings.append("No market price: priced off the zero curve")
            else:
                clean = trades[-1].price
                row.warnings.append("No market price and no curve: valued at last trade price")
        accrued = terms.accrued_pct(as_of)
        # coupons whose accrual period has ended but which are not yet paid (payment date rolled)
        receivable = sum(
            cf.amount or 0.0
            for t in trades
            for cf in t.cashflows
            if cf.status != CashflowStatus.CANCELLED
            and cf.accrual_end is not None
            and cf.accrual_end <= as_of < cf.payment_date
        )
        market_value = qty * (clean + accrued) / 100.0 + receivable

    cash = sum(settlement_amount(t) + _paid_cash(t, as_of) for t in trades)
    clean_unrealized = (clean - avg) * qty / 100.0
    row.quantity, row.avg_cost, row.market_price = qty, avg or None, clean
    row.market_value = market_value
    if matured:  # redemption crystallises the clean P&L
        row.realized_pnl, row.unrealized_pnl = realized + clean_unrealized, 0.0
        row.quantity = 0.0
    else:
        row.realized_pnl, row.unrealized_pnl = realized, clean_unrealized
    row.total_pnl = market_value + cash
    row.carry_pnl = row.total_pnl - row.realized_pnl - row.unrealized_pnl


def _irs_position(s: Session, row: PositionRow, trade: Trade, as_of: date) -> None:
    terms = irs_terms_of(trade)
    row.quantity = side_sign(trade.side) * trade.quantity
    row.market_price = terms.fixed_rate
    paid = _paid_cash(trade, as_of)
    curve = md.get_curve(s, trade.currency, as_of)
    if curve is None:
        row.warnings.append(f"No {trade.currency} curve: swap not marked to market")
        mv = 0.0
    else:
        flows = [
            PricedCashflow(
                cf_type=cf.cf_type,
                payment_date=cf.payment_date,
                notional=cf.notional,
                accrual_start=cf.accrual_start,
                accrual_end=cf.accrual_end,
                day_count_fraction=cf.day_count_fraction,
                rate=cf.rate,
                spread=cf.spread,
                amount=cf.amount,
            )
            for cf in trade.cashflows
            if cf.status != CashflowStatus.CANCELLED
        ]
        mv = cashflows_pv(flows, curve, as_of, terms.float_day_count)
        if terms.maturity_date > as_of:
            row.dv01 = irs_dv01(terms, trade.side, trade.quantity, curve, as_of)
    row.market_value = mv
    row.realized_pnl = paid
    row.unrealized_pnl = mv
    row.total_pnl = mv + paid


def _round_row(row: PositionRow) -> None:
    for name in ("market_value", "realized_pnl", "unrealized_pnl", "carry_pnl", "total_pnl"):
        setattr(row, name, round(getattr(row, name), 2) + 0.0)  # + 0.0 turns -0.0 into 0.0
    if row.dv01 is not None:
        row.dv01 = round(row.dv01, 2)


def positions(s: Session, as_of: date, book_code: str | None = None) -> list[PositionRow]:
    groups: dict[tuple[str, str, str], list[Trade]] = defaultdict(list)
    for t in _trades(s, as_of, book_code):
        key_inst = t.instrument.symbol if t.instrument else t.trade_ref
        groups[(t.book.code, t.product_type, key_inst)].append(t)

    rows: list[PositionRow] = []
    for (book, product, inst), trades in sorted(groups.items()):
        row = PositionRow(
            book=book,
            product_type=product,
            instrument=inst,
            currency=trades[0].currency,
            trade_count=len(trades),
        )
        if product == ProductType.EQUITY:
            _equity_position(s, row, trades, as_of)
        elif product == ProductType.BOND:
            _bond_position(s, row, trades, as_of)
        else:
            _irs_position(s, row, trades[0], as_of)
        _round_row(row)
        rows.append(row)
    return rows


def _totals(rows: list[PositionRow]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for r in rows:
        out[r.currency] += r.total_pnl
    return {k: round(v, 2) for k, v in sorted(out.items())}


def pnl_report(s: Session, as_of: date, book_code: str | None = None) -> PnlReport:
    currency = ref.get_book(s, book_code).base_currency if book_code else "EUR"
    prev = calendar_for_currency(currency).previous_business_day(as_of)
    today_rows = positions(s, as_of, book_code)
    prev_totals = _totals(positions(s, prev, book_code))
    today_totals = _totals(today_rows)
    daily = {
        ccy: round(today_totals.get(ccy, 0.0) - prev_totals.get(ccy, 0.0), 2)
        for ccy in sorted(set(today_totals) | set(prev_totals))
    }
    return PnlReport(
        as_of=as_of,
        previous_date=prev,
        book=book_code,
        total_pnl=today_totals,
        daily_pnl=daily,
        positions=today_rows,
    )
