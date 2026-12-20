"""Trade confirmation workflow over FIX: send, receive acknowledgements, match, affirm."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tradeflow.config import settings
from tradeflow.db.models import Confirmation, Trade
from tradeflow.domain.enums import (
    ConfirmationStatus,
    Direction,
    EventType,
    ExceptionCategory,
    ProductType,
    TradeStatus,
)
from tradeflow.fix import tags as T
from tradeflow.fix.builder import (
    ConfirmationData,
    build_trade_capture_report,
    trade_report_id,
)
from tradeflow.fix.message import FixMessage, FixParseError
from tradeflow.services.errors import BusinessRuleError, ConflictError, NotFoundError
from tradeflow.services.events import raise_exception, record_event

PRICE_TOLERANCE = 1e-6


def _next_seq(s: Session, direction: Direction) -> int:
    current = s.scalar(
        select(func.max(Confirmation.seq_num)).where(Confirmation.direction == direction.value)
    )
    return (current or 0) + 1


def confirmation_data(trade: Trade) -> ConfirmationData:
    from tradeflow.services.trade_service import irs_terms_of, settlement_amount

    inst = trade.instrument
    data = ConfirmationData(
        trade_ref=trade.trade_ref,
        version=trade.version,
        product_type=trade.product_type,
        side=trade.side,
        quantity=trade.quantity,
        price=trade.price,
        currency=trade.currency,
        trade_date=trade.trade_date,
        settlement_date=trade.settlement_date,
        book_code=trade.book.code,
        counterparty_code=trade.counterparty.code,
        counterparty_lei=trade.counterparty.lei,
        symbol=inst.symbol if inst else None,
        isin=inst.isin if inst else None,
    )
    if trade.product_type == ProductType.EQUITY:
        data.gross_amount = trade.quantity * (trade.price or 0)
        data.net_money = abs(settlement_amount(trade))
    elif trade.product_type == ProductType.BOND:
        data.coupon_rate = inst.coupon_rate if inst else None
        data.maturity_date = inst.maturity_date if inst else None
        data.gross_amount = trade.quantity * (trade.price or 0) / 100.0
        data.accrued_interest = trade.quantity * (trade.accrued_interest or 0) / 100.0
        data.net_money = abs(settlement_amount(trade))
    elif trade.product_type == ProductType.IRS:
        terms = irs_terms_of(trade)
        data.start_date = terms.start_date
        data.maturity_date = terms.maturity_date
        data.fixed_rate = terms.fixed_rate
        data.float_index = terms.float_index
        data.float_spread_bp = round(terms.float_spread * 10_000, 4)
    return data


def _store(
    s: Session,
    trade: Trade,
    msg: FixMessage,
    direction: Direction,
    status: ConfirmationStatus,
    detail: str = "",
) -> Confirmation:
    conf = Confirmation(
        trade_id=trade.id,
        trade_version=trade.version,
        direction=direction.value,
        msg_type=msg.msg_type,
        trade_report_id=msg.require(T.TradeReportID),
        seq_num=int(msg.get(T.MsgSeqNum, "0")),
        status=status.value,
        raw_message=msg.encode(),
        detail=detail,
    )
    trade.confirmations.append(conf)
    s.flush()
    return conf


def send_confirmation(
    s: Session, key: int | str, *, user: str = "system", business_date: date | None = None
) -> Confirmation:
    from tradeflow.services.trade_service import get_trade

    trade = get_trade(s, key)
    if trade.status != TradeStatus.VALIDATED:
        raise ConflictError(f"{trade.trade_ref} is {trade.status}; only VALIDATED trades can be confirmed")
    previous = [c for c in trade.confirmations if c.direction == Direction.OUTBOUND and c.msg_type == "AE"]
    pending = [
        c for c in previous if c.trade_version == trade.version and c.status == ConfirmationStatus.SENT
    ]
    if pending:
        raise ConflictError(f"A confirmation for version {trade.version} is already awaiting acknowledgement")

    ref_id = previous[-1].trade_report_id if previous else None
    attempts = sum(1 for c in previous if c.trade_version == trade.version)
    report_id = trade_report_id(trade.trade_ref, trade.version)
    if attempts:
        report_id += f"-R{attempts + 1}"  # re-send of the same version (e.g. after a dispute)
    msg = build_trade_capture_report(
        confirmation_data(trade),
        trans_type=T.TRANS_REPLACE if ref_id else T.TRANS_NEW,
        seq_num=_next_seq(s, Direction.OUTBOUND),
        sender=settings.fix_sender_comp_id,
        target=settings.fix_target_comp_id,
        ref_report_id=ref_id,
        report_id=report_id,
    )
    conf = _store(s, trade, msg, Direction.OUTBOUND, ConfirmationStatus.SENT)
    record_event(
        s,
        trade,
        EventType.CONFIRMATION_SENT,
        business_date or date.today(),
        {"trade_report_id": conf.trade_report_id, "trans_type": "REPLACE" if ref_id else "NEW"},
        user,
    )
    return conf


def send_cancellation(s: Session, trade: Trade, *, business_date: date | None = None) -> Confirmation:
    last = [c for c in trade.confirmations if c.direction == Direction.OUTBOUND and c.msg_type == "AE"]
    msg = build_trade_capture_report(
        confirmation_data(trade),
        trans_type=T.TRANS_CANCEL,
        seq_num=_next_seq(s, Direction.OUTBOUND),
        sender=settings.fix_sender_comp_id,
        target=settings.fix_target_comp_id,
        ref_report_id=last[-1].trade_report_id if last else None,
        report_id=f"{trade_report_id(trade.trade_ref, trade.version)}-CXL",  # own id, so the ack can match it
    )
    return _store(s, trade, msg, Direction.OUTBOUND, ConfirmationStatus.SENT, "Cancellation notice")


def _mismatches(outbound: FixMessage, ack: FixMessage) -> list[str]:
    problems = []
    for tag, label in ((T.LastQty, "quantity"), (T.LastPx, "price")):
        ours, theirs = outbound.get(tag), ack.get(tag)
        if theirs is None or ours is None:
            continue
        if abs(float(ours) - float(theirs)) > PRICE_TOLERANCE * max(1.0, abs(float(ours))):
            problems.append(f"{label}: ours={ours} theirs={theirs}")
    ours, theirs = outbound.get(T.SettlDate), ack.get(T.SettlDate)
    if theirs and ours and ours != theirs:
        problems.append(f"settlement date: ours={ours} theirs={theirs}")
    return problems


def process_inbound(
    s: Session, raw: str, *, user: str = "fix-gateway", business_date: date | None = None
) -> Confirmation:
    """Handle a TradeCaptureReportAck (35=AR) from the counterparty."""
    try:
        ack = FixMessage.decode(raw)
    except FixParseError as exc:
        raise BusinessRuleError(f"Invalid FIX message: {exc}", code="FIX_PARSE_ERROR") from exc
    if ack.msg_type != T.MSG_TRADE_CAPTURE_REPORT_ACK:
        raise BusinessRuleError(f"Unsupported inbound MsgType {ack.msg_type}; expected AR")

    report_id = ack.require(T.TradeReportID)
    outbound = s.scalar(
        select(Confirmation).where(
            Confirmation.trade_report_id == report_id, Confirmation.direction == Direction.OUTBOUND.value
        )
    )
    if outbound is None:
        raise NotFoundError("Outbound confirmation", report_id)
    trade = outbound.trade
    bdate = business_date or date.today()
    status = ack.get(T.TrdRptStatus)

    if outbound.status != ConfirmationStatus.SENT:
        raise ConflictError(
            f"Acknowledgement for {report_id} ignored: outbound confirmation is {outbound.status}"
        )

    # Acknowledgement of a cancellation notice: no lifecycle change.
    if report_id.endswith("-CXL"):
        outbound.status = ConfirmationStatus.AFFIRMED.value
        return _store(
            s, trade, ack, Direction.INBOUND, ConfirmationStatus.AFFIRMED, "Cancellation acknowledged"
        )

    if status == T.TRD_RPT_STATUS_REJECTED:
        reason = ack.get(T.Text, "no reason given")
        outbound.status = ConfirmationStatus.REJECTED.value
        inbound = _store(s, trade, ack, Direction.INBOUND, ConfirmationStatus.REJECTED, reason)
        record_event(s, trade, EventType.CONFIRMATION_REJECTED, bdate, {"reason": reason}, user)
        raise_exception(
            s,
            ExceptionCategory.CONFIRMATION_REJECTED,
            f"{report_id} rejected by counterparty: {reason}",
            bdate,
            trade,
        )
        return inbound

    problems = _mismatches(FixMessage.decode(outbound.raw_message), ack)
    if problems:
        detail = "; ".join(problems)
        outbound.status = ConfirmationStatus.DISPUTED.value
        inbound = _store(s, trade, ack, Direction.INBOUND, ConfirmationStatus.DISPUTED, detail)
        record_event(
            s, trade, EventType.CONFIRMATION_REJECTED, bdate, {"reason": "mismatch", "detail": detail}, user
        )
        raise_exception(s, ExceptionCategory.CONFIRMATION_MISMATCH, f"{report_id}: {detail}", bdate, trade)
        return inbound

    outbound.status = ConfirmationStatus.AFFIRMED.value
    inbound = _store(s, trade, ack, Direction.INBOUND, ConfirmationStatus.AFFIRMED, "Matched")
    record_event(s, trade, EventType.CONFIRM, bdate, {"trade_report_id": report_id, "method": "FIX"}, user)
    return inbound


def manual_confirm(
    s: Session, key: int | str, comment: str, *, user: str = "system", business_date: date | None = None
) -> Trade:
    """Confirm outside FIX (paper / phone affirmation). Requires a comment for the audit trail."""
    from tradeflow.services.trade_service import get_trade

    trade = get_trade(s, key)
    for c in trade.confirmations:
        if c.direction == Direction.OUTBOUND and c.status == ConfirmationStatus.SENT:
            c.status = ConfirmationStatus.AFFIRMED.value
    record_event(
        s,
        trade,
        EventType.CONFIRM,
        business_date or date.today(),
        {"method": "MANUAL", "comment": comment},
        user,
    )
    return trade


def list_confirmations(s: Session, key: int | str) -> list[Confirmation]:
    from tradeflow.services.trade_service import get_trade

    return list(get_trade(s, key).confirmations)


def latest_report_id(trade: Trade) -> str:
    return trade_report_id(trade.trade_ref, trade.version)
