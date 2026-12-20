"""Build and interpret trade confirmation messages.

Outbound: ``TradeCaptureReport`` (35=AE) — New (487=0), Replace (487=2) after an amendment,
Cancel (487=1) after a cancellation.

Inbound: ``TradeCaptureReportAck`` (35=AR) from the counterparty — Accepted (939=0) or
Rejected (939=1). For matching purposes the counterparty echoes the economic fields it booked
(LastQty, LastPx, SettlDate); TradeFlow compares them with its own version of the trade.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from tradeflow.fix import tags as T
from tradeflow.fix.message import FixMessage


@dataclass
class ConfirmationData:
    trade_ref: str
    version: int
    product_type: str
    side: str
    quantity: float
    price: float | None
    currency: str
    trade_date: date
    settlement_date: date
    book_code: str
    counterparty_code: str
    counterparty_lei: str | None
    symbol: str | None = None
    isin: str | None = None
    coupon_rate: float | None = None
    maturity_date: date | None = None
    accrued_interest: float | None = None
    gross_amount: float | None = None
    net_money: float | None = None
    # IRS
    start_date: date | None = None
    fixed_rate: float | None = None
    float_index: str | None = None
    float_spread_bp: float | None = None


def trade_report_id(trade_ref: str, version: int) -> str:
    return f"{trade_ref}-V{version}"


def fix_date(d: date) -> str:
    return d.strftime("%Y%m%d")


def fix_timestamp(ts: datetime | None = None) -> str:
    ts = ts or datetime.now(UTC)
    return ts.strftime("%Y%m%d-%H:%M:%S.") + f"{ts.microsecond // 1000:03d}"


def _fix_side(side: str) -> str:
    # IRS convention used here: the payer of the fixed leg is the "buyer" of the swap.
    return T.SIDE_BUY if side in ("BUY", "PAY_FIXED") else T.SIDE_SELL


def build_trade_capture_report(
    data: ConfirmationData,
    *,
    trans_type: str = T.TRANS_NEW,
    seq_num: int = 1,
    sender: str = "TRADEFLOW",
    target: str = "CPTYGW",
    sending_time: datetime | None = None,
    ref_report_id: str | None = None,
    report_id: str | None = None,
) -> FixMessage:
    msg = FixMessage(T.MSG_TRADE_CAPTURE_REPORT)
    msg.append(T.SenderCompID, sender)
    msg.append(T.TargetCompID, target)
    msg.append(T.MsgSeqNum, seq_num)
    msg.append(T.SendingTime, fix_timestamp(sending_time))

    msg.append(T.TradeReportID, report_id or trade_report_id(data.trade_ref, data.version))
    msg.append(T.TradeReportTransType, trans_type)
    msg.append(T.TradeReportType, "0")  # Submit
    if ref_report_id:
        msg.append(T.TradeReportRefID, ref_report_id)
    msg.append(T.ExecID, data.trade_ref)

    # Instrument block
    msg.append(T.Symbol, data.symbol or (data.float_index and f"IRS-{data.float_index}") or "N/A")
    if data.isin:
        msg.append(T.SecurityID, data.isin)
        msg.append(T.SecurityIDSource, T.SECURITY_ID_ISIN)
    msg.append(T.SecurityType, T.SECURITY_TYPES.get(data.product_type, data.product_type))
    if data.maturity_date:
        msg.append(T.MaturityDate, fix_date(data.maturity_date))
    if data.coupon_rate is not None:
        msg.append(T.CouponRate, round(data.coupon_rate * 100, 8))  # FIX expresses rates in percent

    # Economics
    msg.append(T.LastQty, data.quantity)
    if data.price is not None:
        msg.append(T.LastPx, data.price)
    if data.fixed_rate is not None:
        msg.append(T.LastPx, round(data.fixed_rate * 100, 8))  # swap "price" = fixed rate in %
    msg.append(T.TradeDate, fix_date(data.trade_date))
    msg.append(T.SettlDate, fix_date(data.settlement_date))
    msg.append(T.Currency, data.currency)
    if data.start_date:
        msg.append(T.StartDate, fix_date(data.start_date))
        msg.append(T.EndDate, fix_date(data.maturity_date or data.start_date))
    if data.float_index:
        msg.append(T.BenchmarkSecurityID, data.float_index)
    if data.float_spread_bp is not None:
        msg.append(T.Spread, data.float_spread_bp)
    if data.gross_amount is not None:
        msg.append(T.GrossTradeAmt, round(data.gross_amount, 2))

    # Side group (NoSides = 1)
    msg.append(T.NoSides, 1)
    msg.append(T.Side, _fix_side(data.side))
    msg.append(T.OrderID, data.trade_ref)
    msg.append(T.Account, data.book_code)
    msg.append(T.NoPartyIDs, 1)
    if data.counterparty_lei:
        msg.append(T.PartyID, data.counterparty_lei)
        msg.append(T.PartyIDSource, T.PARTY_ID_LEI)
    else:
        msg.append(T.PartyID, data.counterparty_code)
        msg.append(T.PartyIDSource, T.PARTY_ID_PROPRIETARY)
    msg.append(T.PartyRole, T.PARTY_ROLE_CONTRA_FIRM)
    if data.accrued_interest is not None:
        msg.append(T.AccruedInterestAmt, round(data.accrued_interest, 2))
    if data.net_money is not None:
        msg.append(T.NetMoney, round(data.net_money, 2))
    return msg


def build_trade_capture_report_ack(
    report: FixMessage,
    *,
    accepted: bool = True,
    reject_reason: str | None = None,
    override_qty: float | None = None,
    override_px: float | None = None,
    seq_num: int = 1,
    sending_time: datetime | None = None,
) -> FixMessage:
    """Simulate the counterparty's answer to one of our reports (used by tests and the demo)."""
    ack = FixMessage(T.MSG_TRADE_CAPTURE_REPORT_ACK)
    ack.append(T.SenderCompID, report.get(T.TargetCompID))
    ack.append(T.TargetCompID, report.get(T.SenderCompID))
    ack.append(T.MsgSeqNum, seq_num)
    ack.append(T.SendingTime, fix_timestamp(sending_time))
    ack.append(T.TradeReportID, report.require(T.TradeReportID))
    ack.append(T.TradeReportTransType, report.get(T.TradeReportTransType, T.TRANS_NEW))
    ack.append(T.ExecID, report.get(T.ExecID))
    ack.append(T.TrdRptStatus, T.TRD_RPT_STATUS_ACCEPTED if accepted else T.TRD_RPT_STATUS_REJECTED)
    if not accepted:
        ack.append(T.TradeReportRejectReason, "99")  # Other
        ack.append(T.Text, reject_reason or "Rejected by counterparty")
    ack.append(T.LastQty, override_qty if override_qty is not None else report.get(T.LastQty))
    ack.append(T.LastPx, override_px if override_px is not None else report.get(T.LastPx))
    ack.append(T.SettlDate, report.get(T.SettlDate))
    return ack
