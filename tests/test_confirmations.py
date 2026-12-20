import pytest

from conftest import bond, equity
from tradeflow.domain.enums import ConfirmationStatus, TradeStatus
from tradeflow.fix.builder import build_trade_capture_report_ack
from tradeflow.fix.message import FixMessage
from tradeflow.services import confirmation_service as cs
from tradeflow.services import lifecycle_service as lc
from tradeflow.services import trade_service as ts
from tradeflow.services.errors import BusinessRuleError, ConflictError, NotFoundError


def validated(session, payload):
    t = ts.capture_trade(session, payload)
    ts.validate(session, t.trade_ref)
    return t


def answer(session, conf, **kw):
    ack = build_trade_capture_report_ack(FixMessage.decode(conf.raw_message), **kw)
    return cs.process_inbound(session, ack.encode("|"))


def test_affirmed_confirmation_confirms_trade(session):
    t = validated(session, equity())
    conf = cs.send_confirmation(session, t.trade_ref)
    assert conf.status == ConfirmationStatus.SENT and conf.direction == "OUTBOUND"
    inbound = answer(session, conf)
    assert inbound.status == ConfirmationStatus.AFFIRMED
    assert conf.status == ConfirmationStatus.AFFIRMED
    assert t.status == TradeStatus.CONFIRMED
    assert t.events[-1].payload["method"] == "FIX"


def test_rejection_raises_exception(session):
    t = validated(session, equity())
    conf = cs.send_confirmation(session, t.trade_ref)
    answer(session, conf, accepted=False, reject_reason="Trade unknown")
    assert t.status == TradeStatus.VALIDATED
    assert conf.status == ConfirmationStatus.REJECTED
    exc = lc.list_exceptions(session)[-1]
    assert exc.category == "CONFIRMATION_REJECTED" and "Trade unknown" in exc.message


def test_mismatch_disputes_then_resend_as_replace(session):
    t = validated(session, bond())
    first = cs.send_confirmation(session, t.trade_ref)
    answer(session, first, override_px=101.5)
    assert first.status == ConfirmationStatus.DISPUTED
    assert lc.list_exceptions(session)[-1].category == "CONFIRMATION_MISMATCH"

    second = cs.send_confirmation(session, t.trade_ref)
    assert second.trade_report_id == f"{t.trade_ref}-V1-R2"
    decoded = FixMessage.decode(second.raw_message)
    assert decoded.get(487) == "2" and decoded.get(572) == first.trade_report_id
    answer(session, second)
    assert t.status == TradeStatus.CONFIRMED


def test_one_pending_confirmation_per_version(session):
    t = validated(session, equity())
    cs.send_confirmation(session, t.trade_ref)
    with pytest.raises(ConflictError):
        cs.send_confirmation(session, t.trade_ref)


def test_only_validated_trades_can_be_sent(session):
    t = ts.capture_trade(session, equity())
    with pytest.raises(ConflictError):
        cs.send_confirmation(session, t.trade_ref)


def test_stale_ack_after_amend_is_ignored(session):
    from tradeflow.schemas import AmendIn

    t = validated(session, equity())
    conf = cs.send_confirmation(session, t.trade_ref)
    ts.amend(session, t.trade_ref, AmendIn(reason="price fix", price=56.7))
    with pytest.raises(ConflictError):
        answer(session, conf)
    assert t.status == TradeStatus.PENDING


def test_manual_confirmation(session):
    t = validated(session, equity())
    conf = cs.send_confirmation(session, t.trade_ref)
    cs.manual_confirm(session, t.trade_ref, "Affirmed by phone")
    assert t.status == TradeStatus.CONFIRMED
    assert conf.status == ConfirmationStatus.AFFIRMED
    assert t.events[-1].payload == {"method": "MANUAL", "comment": "Affirmed by phone"}


def test_bad_inbound_messages(session):
    with pytest.raises(BusinessRuleError):
        cs.process_inbound(session, "8=FIX.4.4|9=5|35=AR|10=000|")
    with pytest.raises(BusinessRuleError):
        cs.process_inbound(session, FixMessage("AE", [(571, "X")]).encode())
    with pytest.raises(NotFoundError):
        cs.process_inbound(session, FixMessage("AR", [(571, "UNKNOWN")]).encode())


def test_cancellation_ack(session):
    t = validated(session, equity())
    cs.send_confirmation(session, t.trade_ref)
    ts.cancel(session, t.trade_ref, "duplicate")
    cxl = t.confirmations[-1]
    inbound = answer(session, cxl)
    assert inbound.detail == "Cancellation acknowledged"
    assert t.status == TradeStatus.CANCELLED
