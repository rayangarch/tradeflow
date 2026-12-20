from datetime import date

import pytest

from conftest import bond, equity, irs
from tradeflow.db.models import Confirmation
from tradeflow.domain.enums import CashflowStatus, ConfirmationStatus, TradeStatus
from tradeflow.schemas import AmendIn, InstrumentIn
from tradeflow.services import confirmation_service as cs
from tradeflow.services import reference_service as ref
from tradeflow.services import trade_service as ts
from tradeflow.services.errors import BusinessRuleError, ConflictError, NotFoundError


class TestCapture:
    def test_equity_defaults(self, session):
        t = ts.capture_trade(session, equity(trade_date=date(2026, 4, 2)))
        assert t.trade_ref == f"TF-{t.id:06d}"
        assert t.status == TradeStatus.PENDING and t.version == 1
        assert t.settlement_date == date(2026, 4, 8)  # T+2 over Good Friday and Easter Monday
        assert [e.event_type for e in t.events] == ["NEW"]
        assert len(t.versions) == 1 and t.versions[0].snapshot["instrument"] == "AURA"
        assert t.cashflows == []

    def test_bond_accrued_and_cashflows(self, session):
        t = ts.capture_trade(session, bond())
        assert t.settlement_date == date(2026, 6, 5)
        assert t.accrued_interest == pytest.approx(4.25 / 2 * 66 / 183)
        assert {cf.cf_type for cf in t.cashflows} == {"COUPON", "PRINCIPAL"}
        assert ts.settlement_amount(t) == pytest.approx(-1_000_000 * (101.55 + t.accrued_interest) / 100)

    def test_irs_start_defaults_to_spot(self, session):
        t = ts.capture_trade(session, irs())
        assert t.economics["start_date"] == "2026-06-09"
        assert t.economics["currency"] == "EUR"
        assert len(t.cashflows) == 15
        assert ts.maturity_of(t) == date(2031, 6, 9)

    def test_unknown_reference_data(self, session):
        with pytest.raises(NotFoundError):
            ts.capture_trade(session, equity(symbol="NOPE"))
        with pytest.raises(NotFoundError):
            ts.capture_trade(session, equity(counterparty_code="NOPE"))

    def test_lookup_and_search(self, session):
        t = ts.capture_trade(session, equity())
        ts.capture_trade(session, bond())
        assert ts.get_trade(session, t.trade_ref) is t
        assert ts.get_trade(session, str(t.id)) is t
        assert len(ts.list_trades(session, product_type="BOND")) == 1
        assert len(ts.list_trades(session, book_code="EQ-FLOW-PAR", status="pending")) == 1


class TestValidate:
    def test_ok(self, session):
        t = ts.capture_trade(session, equity())
        trade, result = ts.validate(session, t.trade_ref)
        assert result.ok and trade.status == TradeStatus.VALIDATED

    def test_failure_keeps_pending_and_is_logged(self, session):
        t = ts.capture_trade(session, equity(counterparty_code="OLDFIELD"))
        _, result = ts.validate(session, t.trade_ref)
        assert not result.ok
        assert t.status == TradeStatus.PENDING
        assert t.events[-1].event_type == "VALIDATION_FAILED"
        assert t.events[-1].payload["errors"][0]["code"] == "VAL-003"

    def test_fat_finger_uses_market_data(self, session):
        t = ts.capture_trade(session, equity(price=80.0))
        assert {f.code for f in ts.preview_validation(session, t.trade_ref).warnings} == {"VAL-050"}

    def test_off_market_swap_uses_curve(self, session):
        t = ts.capture_trade(session, irs(fixed_rate=0.05))
        assert "VAL-065" in {f.code for f in ts.preview_validation(session, t.trade_ref).warnings}

    def test_book_limit(self, session):
        t = ts.capture_trade(session, equity())
        t.quantity = 60_000_000  # EQ-FLOW-PAR limit is 50m
        assert "VAL-031" in {f.code for f in ts.preview_validation(session, t.trade_ref).errors}

    def test_only_pending(self, session):
        t = ts.capture_trade(session, equity())
        ts.validate(session, t.trade_ref)
        with pytest.raises(ConflictError):
            ts.validate(session, t.trade_ref)


class TestAmendCancel:
    def test_amend_creates_new_version(self, session):
        t = ts.capture_trade(session, irs())
        ts.validate(session, t.trade_ref)
        cs.send_confirmation(session, t.trade_ref)
        t = ts.amend(
            session, t.trade_ref, AmendIn(reason="size up", quantity=12_000_000, irs={"fixed_rate": 0.03})
        )
        assert t.version == 2 and t.status == TradeStatus.PENDING
        assert [v.version for v in t.versions] == [1, 2]
        changes = t.events[-1].payload["changes"]
        assert changes["quantity"] == {"old": 10_000_000, "new": 12_000_000}
        assert changes["economics.fixed_rate"] == {"old": 0.029, "new": 0.03}
        live = [cf for cf in t.cashflows if cf.status != CashflowStatus.CANCELLED]
        assert all(cf.trade_version == 2 for cf in live)
        assert all(abs(cf.notional) == 12_000_000 for cf in live)
        assert t.confirmations[0].status == ConfirmationStatus.SUPERSEDED

    def test_bond_amend_recomputes_accrued(self, session):
        t = ts.capture_trade(session, bond())
        before = t.accrued_interest
        ts.amend(session, t.trade_ref, AmendIn(reason="late settlement", settlement_date=date(2026, 6, 10)))
        assert t.accrued_interest > before

    def test_amend_nothing(self, session):
        t = ts.capture_trade(session, equity())
        with pytest.raises(BusinessRuleError):
            ts.amend(session, t.trade_ref, AmendIn(reason="no-op", quantity=t.quantity))

    def test_amend_invalid_fields(self, session):
        t = ts.capture_trade(session, irs())
        with pytest.raises(BusinessRuleError):
            ts.amend(session, t.trade_ref, AmendIn(reason="x" * 3, price=1.0))
        e = ts.capture_trade(session, equity())
        with pytest.raises(BusinessRuleError):
            ts.amend(session, e.trade_ref, AmendIn(reason="bad", irs={"fixed_rate": 0.01}))

    def test_cannot_amend_settled(self, session):
        t = ts.capture_trade(session, equity())
        t.status = TradeStatus.SETTLED.value
        with pytest.raises(ConflictError):
            ts.amend(session, t.trade_ref, AmendIn(reason="too late", quantity=1))

    def test_cancel(self, session):
        t = ts.capture_trade(session, bond())
        ts.cancel(session, t.trade_ref, "booked twice")
        assert t.status == TradeStatus.CANCELLED
        assert all(cf.status == CashflowStatus.CANCELLED for cf in t.cashflows)
        assert t.confirmations == []  # never sent, so no cancel message either
        with pytest.raises(ConflictError):
            ts.cancel(session, t.trade_ref, "again")

    def test_cancel_after_confirmation_notifies_counterparty(self, session):
        t = ts.capture_trade(session, equity())
        ts.validate(session, t.trade_ref)
        cs.send_confirmation(session, t.trade_ref)
        ts.cancel(session, t.trade_ref, "client error")
        last: Confirmation = t.confirmations[-1]
        assert last.trade_report_id.endswith("-CXL")
        assert "487=1" in last.raw_message


class TestReference:
    def test_bond_static_checks(self, session):
        with pytest.raises(BusinessRuleError):
            ref.create_instrument(session, InstrumentIn(instrument_type="BOND", symbol="B1", currency="EUR"))
        with pytest.raises(ConflictError):
            ref.create_instrument(
                session, InstrumentIn(instrument_type="EQUITY", symbol="AURA", currency="EUR")
            )
