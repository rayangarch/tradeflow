from datetime import date, datetime

import pytest

from tradeflow.fix import tags as T
from tradeflow.fix.builder import (
    ConfirmationData,
    build_trade_capture_report,
    build_trade_capture_report_ack,
)
from tradeflow.fix.message import FixMessage, FixParseError, checksum

FIXED_TIME = datetime(2026, 6, 1, 9, 30, 0, 123000)


def equity_data(**kw) -> ConfirmationData:
    data = dict(
        trade_ref="TF-000001",
        version=1,
        product_type="EQUITY",
        side="BUY",
        quantity=10_000,
        price=56.6,
        currency="EUR",
        trade_date=date(2026, 6, 1),
        settlement_date=date(2026, 6, 3),
        book_code="EQ-FLOW-PAR",
        counterparty_code="ATLAS_AM",
        counterparty_lei="969500ATLASAM0000002",
        symbol="AURA",
        isin="FR00AURA0001",
        gross_amount=566_000,
        net_money=566_000,
    )
    data.update(kw)
    return ConfirmationData(**data)


class TestMessage:
    def test_checksum_and_body_length(self):
        msg = FixMessage("0", [(T.SenderCompID, "A"), (T.TargetCompID, "B")])
        raw = msg.encode()
        body = "35=0\x0149=A\x0156=B\x01"
        assert raw.startswith(f"8=FIX.4.4\x019={len(body)}\x01")
        assert raw.endswith(f"10={checksum(raw[: raw.rindex('10=')].encode())}\x01")

    def test_roundtrip_with_pipes(self):
        msg = FixMessage("AE", [(T.TradeReportID, "X-1"), (T.LastPx, 101.55), (T.Text, "a=b")])
        decoded = FixMessage.decode(msg.encode("|"))
        assert decoded.msg_type == "AE"
        assert decoded.get(T.LastPx) == "101.55"
        assert decoded.get(T.Text) == "a=b"

    def test_float_formatting(self):
        assert FixMessage("AE", [(T.LastQty, 10000.0)]).get(T.LastQty) == "10000"

    @pytest.mark.parametrize(
        "mutate,error",
        [
            (lambda r: r.replace("10=", "10=9", 1), "checksum"),
            (lambda r: r.replace("8=FIX.4.4", "8=FIX.4.2"), "BeginString"),
            (lambda r: r.replace("35=AE\x01", ""), "MsgType"),
            (lambda r: "garbage", "malformed"),
        ],
    )
    def test_rejects_corrupted_messages(self, mutate, error):
        raw = FixMessage("AE", [(T.TradeReportID, "X")]).encode()
        with pytest.raises(FixParseError, match=error):
            FixMessage.decode(mutate(raw))

    def test_tampered_body_detected(self):
        raw = FixMessage("AE", [(T.LastPx, "100")]).encode()
        with pytest.raises(FixParseError):
            FixMessage.decode(raw.replace("31=100", "31=999"))

    def test_rejects_soh_in_value(self):
        with pytest.raises(ValueError):
            FixMessage("AE", [(T.Text, "bad\x01value")])

    def test_require_and_pretty(self):
        msg = FixMessage("AE", [(T.LastQty, 5)])
        with pytest.raises(FixParseError):
            msg.require(T.LastPx)
        assert "LastQty(32)=5" in msg.pretty()
        assert msg.as_dict()["LastQty"] == "5"


class TestTradeCaptureReport:
    def test_equity_report(self):
        msg = build_trade_capture_report(equity_data(), seq_num=7, sending_time=FIXED_TIME)
        assert msg.msg_type == "AE"
        assert msg.get(T.TradeReportID) == "TF-000001-V1"
        assert msg.get(T.TradeReportTransType) == T.TRANS_NEW
        assert msg.get(T.SecurityType) == "CS"
        assert msg.get(T.SecurityIDSource) == "4"
        assert msg.get(T.Side) == "1"
        assert msg.get(T.PartyIDSource) == "N"
        assert msg.get(T.PartyRole) == "17"
        assert msg.get(T.SendingTime) == "20260601-09:30:00.123"
        assert msg.get(T.MsgSeqNum) == "7"
        # Side group order: NoSides must be followed by Side
        tags = [t for t, _ in msg.fields]
        assert tags[tags.index(T.NoSides) + 1] == T.Side
        FixMessage.decode(msg.encode())  # valid on the wire

    def test_replace_and_cancel(self):
        msg = build_trade_capture_report(
            equity_data(version=2), trans_type=T.TRANS_REPLACE, ref_report_id="TF-000001-V1"
        )
        assert msg.get(T.TradeReportTransType) == "2"
        assert msg.get(T.TradeReportRefID) == "TF-000001-V1"

    def test_bond_report(self):
        data = equity_data(
            product_type="BOND", coupon_rate=0.0425, maturity_date=date(2028, 9, 30), accrued_interest=7663.93
        )
        msg = build_trade_capture_report(data)
        assert msg.get(T.SecurityType) == "CORP"
        assert msg.get(T.CouponRate) == "4.25"
        assert msg.get(T.MaturityDate) == "20280930"
        assert msg.get(T.AccruedInterestAmt) == "7663.93"

    def test_swap_report(self):
        data = equity_data(
            product_type="IRS",
            side="RECEIVE_FIXED",
            price=None,
            symbol=None,
            isin=None,
            counterparty_lei=None,
            start_date=date(2026, 6, 9),
            maturity_date=date(2031, 6, 9),
            fixed_rate=0.029,
            float_index="EURIBOR-6M",
            float_spread_bp=0.0,
            gross_amount=None,
            net_money=None,
        )
        msg = build_trade_capture_report(data)
        assert msg.get(T.SecurityType) == "IRS"
        assert msg.get(T.Symbol) == "IRS-EURIBOR-6M"
        assert msg.get(T.LastPx) == "2.9"
        assert msg.get(T.Side) == "2"
        assert msg.get(T.StartDate) == "20260609"
        assert msg.get(T.BenchmarkSecurityID) == "EURIBOR-6M"
        assert msg.get(T.PartyIDSource) == "D"  # no LEI -> proprietary code

    def test_ack(self):
        report = build_trade_capture_report(equity_data())
        ack = build_trade_capture_report_ack(report)
        assert ack.msg_type == "AR"
        assert ack.get(T.SenderCompID) == report.get(T.TargetCompID)
        assert ack.get(T.TrdRptStatus) == "0"
        assert ack.get(T.LastPx) == report.get(T.LastPx)
        rejected = build_trade_capture_report_ack(report, accepted=False, reject_reason="Unknown")
        assert rejected.get(T.TrdRptStatus) == "1" and rejected.get(T.Text) == "Unknown"
        disputed = build_trade_capture_report_ack(report, override_px=56.5)
        assert disputed.get(T.LastPx) == "56.5"


def test_float_values_are_exact_on_the_wire():
    msg = FixMessage("AE", [(T.NetMoney, 5115819.67), (T.Spread, 1e-05), (T.LastQty, 2e6)])
    assert msg.get(T.NetMoney) == "5115819.67"
    assert msg.get(T.Spread) == "0.00001"
    assert msg.get(T.LastQty) == "2000000"
