"""End-of-day (EOD) batch: fixings, settlement, payments, maturities.

The batch is **idempotent**: running it twice for the same business date changes nothing the
second time (statuses gate every step, and open exceptions are de-duplicated). Steps run in the
order an operations team would expect:

1. Apply index fixings to floating cashflows whose fixing date has been reached.
2. Settle confirmed trades whose settlement date has been reached; flag unconfirmed ones.
3. Pay cashflows whose payment date has been reached (settled trades only).
4. Mature trades whose cashflows have all been paid and whose maturity date has passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import Cashflow, CashMovement, OperationalException, Trade
from tradeflow.domain.calendar import TARGET
from tradeflow.domain.enums import (
    CashflowStatus,
    CashflowType,
    CashMovementType,
    EventType,
    ExceptionCategory,
    ProductType,
    TradeStatus,
)
from tradeflow.domain.products import float_amount
from tradeflow.domain.state_machine import LIVE_STATUSES
from tradeflow.services import market_data_service as md
from tradeflow.services.events import raise_exception, record_event
from tradeflow.services.trade_service import maturity_of, settlement_amount

_MOVEMENT_FOR = {
    CashflowType.COUPON: CashMovementType.COUPON,
    CashflowType.PRINCIPAL: CashMovementType.PRINCIPAL,
    CashflowType.FIXED: CashMovementType.SWAP_PAYMENT,
    CashflowType.FLOAT: CashMovementType.SWAP_PAYMENT,
}


@dataclass
class EodReport:
    business_date: date
    fixings_applied: int = 0
    payments_processed: int = 0
    settled: list[str] = field(default_factory=list)
    matured: list[str] = field(default_factory=list)
    new_exceptions: list[str] = field(default_factory=list)


def _live_trade_ids(s: Session) -> select:
    return select(Trade.id).where(Trade.status.in_([st.value for st in LIVE_STATUSES]))


def apply_fixings(s: Session, as_of: date, report: EodReport, user: str) -> None:
    flows = s.scalars(
        select(Cashflow)
        .where(
            Cashflow.cf_type == CashflowType.FLOAT.value,
            Cashflow.status == CashflowStatus.PROJECTED.value,
            Cashflow.fixing_date <= as_of,
            Cashflow.trade_id.in_(_live_trade_ids(s)),
        )
        .order_by(Cashflow.fixing_date, Cashflow.id)
    ).all()
    for cf in flows:
        value = md.get_fixing(s, cf.index_name, cf.fixing_date)
        if value is None:
            exc = raise_exception(
                s,
                ExceptionCategory.MISSING_FIXING,
                f"No {cf.index_name} fixing for {cf.fixing_date} (cashflow {cf.id})",
                as_of,
                cf.trade,
            )
            if exc:
                report.new_exceptions.append(exc.message)
            continue
        cf.rate = value
        cf.amount = float_amount(cf.notional, value, cf.spread, cf.day_count_fraction or 0.0)
        cf.status = CashflowStatus.FIXED.value
        record_event(
            s,
            cf.trade,
            EventType.FIXING,
            as_of,
            {
                "cashflow_id": cf.id,
                "index": cf.index_name,
                "fixing_date": cf.fixing_date.isoformat(),
                "rate": value,
                "amount": round(cf.amount, 2),
            },
            user,
        )
        report.fixings_applied += 1


def settle_trades(s: Session, as_of: date, report: EodReport, user: str) -> None:
    due = s.scalars(
        select(Trade)
        .where(
            Trade.settlement_date <= as_of,
            Trade.status.in_(
                [TradeStatus.PENDING.value, TradeStatus.VALIDATED.value, TradeStatus.CONFIRMED.value]
            ),
        )
        .order_by(Trade.id)
    ).all()
    for trade in due:
        if trade.status != TradeStatus.CONFIRMED:
            exc = raise_exception(
                s,
                ExceptionCategory.UNCONFIRMED_AT_SETTLEMENT,
                f"{trade.trade_ref} reached settlement date {trade.settlement_date} while {trade.status}",
                as_of,
                trade,
            )
            if exc:
                report.new_exceptions.append(exc.message)
            continue
        amount = settlement_amount(trade)
        if trade.product_type != ProductType.IRS:
            s.add(
                CashMovement(
                    trade_id=trade.id,
                    book_id=trade.book_id,
                    movement_type=CashMovementType.SETTLEMENT.value,
                    currency=trade.currency,
                    amount=amount,
                    value_date=trade.settlement_date,
                )
            )
        record_event(s, trade, EventType.SETTLE, as_of, {"settlement_amount": round(amount, 2)}, user)
        report.settled.append(trade.trade_ref)


def process_payments(s: Session, as_of: date, report: EodReport, user: str) -> None:
    flows = s.scalars(
        select(Cashflow)
        .join(Trade)
        .where(
            Cashflow.status == CashflowStatus.FIXED.value,
            Cashflow.payment_date <= as_of,
            Trade.status == TradeStatus.SETTLED.value,
        )
        .order_by(Cashflow.payment_date, Cashflow.id)
    ).all()
    for cf in flows:
        cf.status = CashflowStatus.PAID.value
        s.add(
            CashMovement(
                trade_id=cf.trade_id,
                book_id=cf.trade.book_id,
                cashflow_id=cf.id,
                movement_type=_MOVEMENT_FOR[CashflowType(cf.cf_type)].value,
                currency=cf.currency,
                amount=cf.amount or 0.0,
                value_date=cf.payment_date,
            )
        )
        record_event(
            s,
            cf.trade,
            EventType.COUPON,
            as_of,
            {
                "cashflow_id": cf.id,
                "type": cf.cf_type,
                "payment_date": cf.payment_date.isoformat(),
                "amount": round(cf.amount or 0.0, 2),
            },
            user,
        )
        report.payments_processed += 1


def mature_trades(s: Session, as_of: date, report: EodReport, user: str) -> None:
    candidates = s.scalars(
        select(Trade).where(
            Trade.status == TradeStatus.SETTLED.value, Trade.product_type != ProductType.EQUITY.value
        )
    ).all()
    for trade in candidates:
        maturity = maturity_of(trade)
        if maturity is None or maturity > as_of:
            continue
        outstanding = [
            cf for cf in trade.cashflows if cf.status in (CashflowStatus.PROJECTED, CashflowStatus.FIXED)
        ]
        if outstanding:
            continue
        record_event(s, trade, EventType.MATURITY, as_of, {"maturity_date": maturity.isoformat()}, user)
        report.matured.append(trade.trade_ref)


def run_eod(s: Session, as_of: date, *, user: str = "eod-batch") -> EodReport:
    report = EodReport(business_date=as_of)
    apply_fixings(s, as_of, report, user)
    settle_trades(s, as_of, report, user)
    process_payments(s, as_of, report, user)
    mature_trades(s, as_of, report, user)
    s.flush()
    return report


def run_eod_range(s: Session, start: date, end: date, *, user: str = "eod-batch") -> list[EodReport]:
    """Run the batch for every TARGET business day in [start, end] (catch-up / backfill)."""
    reports = []
    d = start
    while d <= end:
        if TARGET.is_business_day(d):
            reports.append(run_eod(s, d, user=user))
        d += timedelta(days=1)
    return reports


def list_exceptions(s: Session, *, resolved: bool | None = False) -> list[OperationalException]:
    q = select(OperationalException).order_by(OperationalException.id)
    if resolved is not None:
        q = q.where(OperationalException.resolved.is_(resolved))
    return list(s.scalars(q))


def resolve_exception(s: Session, exception_id: int, comment: str) -> OperationalException:
    from datetime import UTC, datetime

    from tradeflow.services.errors import ConflictError, NotFoundError

    exc = s.get(OperationalException, exception_id)
    if exc is None:
        raise NotFoundError("Exception", exception_id)
    if exc.resolved:
        raise ConflictError(f"Exception {exception_id} is already resolved")
    exc.resolved = True
    exc.resolved_at = datetime.now(UTC).replace(tzinfo=None)
    exc.resolution_comment = comment
    s.flush()
    return exc
