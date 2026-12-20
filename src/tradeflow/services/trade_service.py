"""Trade capture, validation, amendment and cancellation."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.config import settings
from tradeflow.db.models import Cashflow, Trade, TradeEvent, TradeVersion
from tradeflow.domain.calendar import calendar_for_currency
from tradeflow.domain.enums import (
    CashflowStatus,
    ConfirmationStatus,
    Direction,
    EventType,
    ProductType,
    Side,
    TradeStatus,
)
from tradeflow.domain.pricing import irs_par_rate
from tradeflow.domain.products import BondTerms, CashflowSpec, IrsTerms, bond_cashflows, irs_cashflows
from tradeflow.domain.state_machine import AMENDABLE_STATUSES, allowed_events
from tradeflow.domain.validation import (
    InstrumentInfo,
    TradeDraft,
    ValidationContext,
    ValidationResult,
    validate_trade,
)
from tradeflow.schemas import AmendIn, BondTradeIn, EquityTradeIn, IrsTradeIn
from tradeflow.services import market_data_service as md
from tradeflow.services import reference_service as ref
from tradeflow.services.errors import BusinessRuleError, ConflictError, NotFoundError
from tradeflow.services.events import record_event

SETTLEMENT_LAG_DAYS = 2


# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------
def get_trade(s: Session, key: int | str) -> Trade:
    if isinstance(key, int) or (isinstance(key, str) and key.isdigit()):
        trade = s.get(Trade, int(key))
    else:
        trade = s.scalar(select(Trade).where(Trade.trade_ref == key))
    if trade is None:
        raise NotFoundError("Trade", key)
    return trade


def list_trades(
    s: Session,
    *,
    status: str | None = None,
    product_type: str | None = None,
    book_code: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[Trade]:
    q = select(Trade).order_by(Trade.id)
    if status:
        q = q.where(Trade.status == status.upper())
    if product_type:
        q = q.where(Trade.product_type == product_type.upper())
    if book_code:
        q = q.where(Trade.book_id == ref.get_book(s, book_code).id)
    return list(s.scalars(q.offset(offset).limit(limit)))


def irs_terms_of(trade: Trade) -> IrsTerms:
    return IrsTerms.from_dict(trade.economics)


def bond_terms_of(trade: Trade) -> BondTerms:
    if trade.instrument is None:
        raise BusinessRuleError(f"{trade.trade_ref} has no instrument")
    return ref.bond_terms(trade.instrument)


def maturity_of(trade: Trade) -> date | None:
    if trade.product_type == ProductType.IRS:
        return irs_terms_of(trade).maturity_date
    if trade.product_type == ProductType.BOND and trade.instrument is not None:
        return trade.instrument.maturity_date
    return None


def snapshot(trade: Trade) -> dict[str, Any]:
    return {
        "trade_ref": trade.trade_ref,
        "external_ref": trade.external_ref,
        "product_type": trade.product_type,
        "side": trade.side,
        "book": trade.book.code,
        "counterparty": trade.counterparty.code,
        "instrument": trade.instrument.symbol if trade.instrument else None,
        "trade_date": trade.trade_date.isoformat(),
        "settlement_date": trade.settlement_date.isoformat(),
        "quantity": trade.quantity,
        "price": trade.price,
        "accrued_interest": trade.accrued_interest,
        "currency": trade.currency,
        "economics": trade.economics,
    }


def _diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    for key in new:
        if key == "economics":
            for k in set(old.get("economics", {})) | set(new.get("economics", {})):
                o, n = old.get("economics", {}).get(k), new.get("economics", {}).get(k)
                if o != n:
                    changes[f"economics.{k}"] = {"old": o, "new": n}
        elif old.get(key) != new.get(key):
            changes[key] = {"old": old.get(key), "new": new.get(key)}
    return changes


def _save_version(s: Session, trade: Trade, reason: str, user: str) -> None:
    s.add(
        TradeVersion(
            trade_id=trade.id, version=trade.version, snapshot=snapshot(trade), reason=reason, created_by=user
        )
    )


def _specs_for(trade: Trade) -> list[CashflowSpec]:
    if trade.product_type == ProductType.BOND:
        return bond_cashflows(bond_terms_of(trade), trade.side, trade.quantity, trade.settlement_date)
    if trade.product_type == ProductType.IRS:
        return irs_cashflows(irs_terms_of(trade), trade.side, trade.quantity)
    return []


def _regenerate_cashflows(s: Session, trade: Trade) -> None:
    for cf in trade.cashflows:
        if cf.status in (CashflowStatus.PROJECTED, CashflowStatus.FIXED):
            cf.status = CashflowStatus.CANCELLED.value
    for spec in _specs_for(trade):
        trade.cashflows.append(
            Cashflow(
                trade_version=trade.version,
                cf_type=spec.cf_type.value,
                status=spec.status.value,
                accrual_start=spec.accrual_start,
                accrual_end=spec.accrual_end,
                fixing_date=spec.fixing_date,
                payment_date=spec.payment_date,
                index_name=spec.index_name,
                notional=spec.notional,
                rate=spec.rate,
                spread=spec.spread,
                day_count_fraction=spec.day_count_fraction,
                amount=spec.amount,
                currency=spec.currency,
            )
        )
    s.flush()


def _refresh_bond_accrued(trade: Trade) -> None:
    if trade.product_type == ProductType.BOND:
        trade.accrued_interest = bond_terms_of(trade).accrued_pct(trade.settlement_date)


def settlement_amount(trade: Trade) -> float:
    """Cash exchanged at settlement, signed from the book's point of view (negative = we pay)."""
    sign = 1 if trade.side in (Side.BUY, Side.PAY_FIXED) else -1
    if trade.product_type == ProductType.EQUITY:
        return -sign * trade.quantity * (trade.price or 0.0)
    if trade.product_type == ProductType.BOND:
        return -sign * trade.quantity * ((trade.price or 0.0) + (trade.accrued_interest or 0.0)) / 100.0
    return 0.0


# --------------------------------------------------------------------------------------------
# Capture
# --------------------------------------------------------------------------------------------
def capture_trade(
    s: Session,
    data: EquityTradeIn | BondTradeIn | IrsTradeIn,
    *,
    user: str = "system",
    business_date: date | None = None,
) -> Trade:
    book = ref.get_book(s, data.book_code)
    cpty = ref.get_counterparty(s, data.counterparty_code)
    cal = calendar_for_currency(data.currency)
    settlement_date = data.settlement_date or cal.add_business_days(data.trade_date, SETTLEMENT_LAG_DAYS)

    trade = Trade(
        trade_ref=f"TMP-{uuid.uuid4().hex[:12]}",
        external_ref=data.external_ref,
        product_type=data.product_type,
        status=TradeStatus.PENDING.value,
        version=1,
        side=data.side,
        book=book,
        counterparty=cpty,
        trade_date=data.trade_date,
        settlement_date=settlement_date,
        quantity=data.quantity,
        currency=data.currency,
        trader=data.trader,
        economics={},
    )

    if isinstance(data, EquityTradeIn | BondTradeIn):
        trade.instrument = ref.get_instrument(s, data.symbol)
        trade.price = data.price
    if isinstance(data, IrsTradeIn):
        terms_payload = data.irs.model_dump()
        terms_payload["start_date"] = terms_payload["start_date"] or settlement_date
        terms_payload["currency"] = data.currency
        try:
            trade.economics = IrsTerms.from_dict(terms_payload).to_dict()
        except (TypeError, ValueError) as exc:
            raise BusinessRuleError(f"Invalid IRS terms: {exc}") from exc

    s.add(trade)
    s.flush()
    trade.trade_ref = f"TF-{trade.id:06d}"
    try:
        _refresh_bond_accrued(trade)
        _regenerate_cashflows(s, trade)
    except ValueError as exc:
        raise BusinessRuleError(f"Cannot build cashflows: {exc}") from exc
    _save_version(s, trade, "New trade", user)
    s.add(trade)
    # NEW is recorded directly: the trade is born PENDING.
    s.add(
        TradeEvent(
            trade_id=trade.id,
            version=1,
            event_type=EventType.NEW.value,
            business_date=business_date or data.trade_date,
            from_status=None,
            to_status=TradeStatus.PENDING.value,
            payload={"trade": snapshot(trade)},
            created_by=user,
        )
    )
    s.flush()
    return trade


# --------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------
def _validation_inputs(s: Session, trade: Trade) -> tuple[TradeDraft, ValidationContext]:
    irs_terms = irs_terms_of(trade) if trade.product_type == ProductType.IRS else None
    instrument_info = None
    last_px = None
    if trade.instrument is not None:
        inst = trade.instrument
        instrument_info = InstrumentInfo(
            instrument_type=ProductType(inst.instrument_type),
            currency=inst.currency,
            maturity_date=inst.maturity_date,
            active=inst.active,
        )
        last_px = md.last_price(s, inst.id, trade.trade_date)
    par = None
    if irs_terms is not None:
        curve = md.get_curve(s, trade.currency, trade.trade_date)
        if curve is not None:
            par = irs_par_rate(irs_terms, curve)

    draft = TradeDraft(
        product_type=ProductType(trade.product_type),
        side=Side(trade.side),
        trade_date=trade.trade_date,
        settlement_date=trade.settlement_date,
        quantity=trade.quantity,
        currency=trade.currency,
        price=trade.price,
        irs_terms=irs_terms,
    )
    ctx = ValidationContext(
        counterparty_active=trade.counterparty.active,
        instrument=instrument_info,
        last_market_price=last_px,
        market_par_rate=par,
        fat_finger_tolerance=settings.fat_finger_tolerance,
        max_notional=trade.book.max_notional,
    )
    return draft, ctx


def validate(
    s: Session, key: int | str, *, user: str = "system", business_date: date | None = None
) -> tuple[Trade, ValidationResult]:
    trade = get_trade(s, key)
    if trade.status != TradeStatus.PENDING:
        raise ConflictError(f"{trade.trade_ref} is {trade.status}; only PENDING trades can be validated")
    draft, ctx = _validation_inputs(s, trade)
    result = validate_trade(draft, ctx)
    event = EventType.VALIDATE if result.ok else EventType.VALIDATION_FAILED
    record_event(s, trade, event, business_date or date.today(), result.to_dict(), user)
    return trade, result


def preview_validation(s: Session, key: int | str) -> ValidationResult:
    trade = get_trade(s, key)
    return validate_trade(*_validation_inputs(s, trade))


# --------------------------------------------------------------------------------------------
# Amend / cancel
# --------------------------------------------------------------------------------------------
def amend(
    s: Session, key: int | str, data: AmendIn, *, user: str = "system", business_date: date | None = None
) -> Trade:
    trade = get_trade(s, key)
    if trade.status not in AMENDABLE_STATUSES:
        raise ConflictError(f"{trade.trade_ref} is {trade.status} and can no longer be amended")
    before = snapshot(trade)

    if data.quantity is not None:
        trade.quantity = data.quantity
    if data.price is not None:
        if trade.product_type == ProductType.IRS:
            raise BusinessRuleError("Use irs.fixed_rate to amend the price of a swap")
        trade.price = data.price
    if data.trade_date is not None:
        trade.trade_date = data.trade_date
    if data.settlement_date is not None:
        trade.settlement_date = data.settlement_date
    if data.counterparty_code is not None:
        trade.counterparty = ref.get_counterparty(s, data.counterparty_code)
    if data.book_code is not None:
        trade.book = ref.get_book(s, data.book_code)
    if data.external_ref is not None:
        trade.external_ref = data.external_ref
    if data.irs:
        if trade.product_type != ProductType.IRS:
            raise BusinessRuleError("irs terms can only be amended on IRS trades")
        merged = {**trade.economics, **data.irs}
        try:
            trade.economics = IrsTerms.from_dict(merged).to_dict()
        except (TypeError, ValueError) as exc:
            raise BusinessRuleError(f"Invalid IRS terms: {exc}") from exc

    _refresh_bond_accrued(trade)
    after = snapshot(trade)
    changes = _diff(before, after)
    if not changes:
        raise BusinessRuleError("Amendment does not change anything")

    trade.version += 1
    record_event(
        s,
        trade,
        EventType.AMEND,
        business_date or date.today(),
        {"reason": data.reason, "changes": changes},
        user,
    )
    for conf in trade.confirmations:
        if conf.direction == Direction.OUTBOUND and conf.status in (
            ConfirmationStatus.SENT,
            ConfirmationStatus.AFFIRMED,
        ):
            conf.status = ConfirmationStatus.SUPERSEDED.value
    _regenerate_cashflows(s, trade)
    _save_version(s, trade, data.reason, user)
    s.flush()
    return trade


def cancel(
    s: Session, key: int | str, reason: str, *, user: str = "system", business_date: date | None = None
) -> Trade:
    trade = get_trade(s, key)
    was_confirmed_externally = any(c.direction == Direction.OUTBOUND for c in trade.confirmations)
    bdate = business_date or date.today()
    record_event(s, trade, EventType.CANCEL, bdate, {"reason": reason}, user)
    for cf in trade.cashflows:
        if cf.status != CashflowStatus.PAID:
            cf.status = CashflowStatus.CANCELLED.value
    if was_confirmed_externally:
        from tradeflow.services.confirmation_service import send_cancellation

        send_cancellation(s, trade, business_date=bdate)
    s.flush()
    return trade


def allowed_actions(trade: Trade) -> list[str]:
    return [e.value for e in allowed_events(trade.status)]
