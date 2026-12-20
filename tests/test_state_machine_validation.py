from datetime import date

import pytest

from tradeflow.domain.enums import EventType as E
from tradeflow.domain.enums import ProductType, Side
from tradeflow.domain.enums import TradeStatus as S
from tradeflow.domain.products import IrsTerms
from tradeflow.domain.state_machine import (
    AMENDABLE_STATUSES,
    TERMINAL_STATUSES,
    InvalidTransitionError,
    allowed_events,
    next_status,
)
from tradeflow.domain.validation import InstrumentInfo, TradeDraft, ValidationContext, validate_trade


class TestStateMachine:
    def test_happy_path(self):
        status = S.PENDING
        for event in (E.VALIDATE, E.CONFIRMATION_SENT, E.CONFIRM, E.SETTLE, E.COUPON, E.MATURITY):
            status = next_status(status, event, ProductType.BOND)
        assert status == S.MATURED

    def test_amend_resets_to_pending(self):
        for status in (S.PENDING, S.VALIDATED, S.CONFIRMED):
            assert next_status(status, E.AMEND) == S.PENDING

    @pytest.mark.parametrize(
        "status,event",
        [
            (S.PENDING, E.CONFIRM),  # cannot skip validation
            (S.PENDING, E.SETTLE),
            (S.SETTLED, E.AMEND),  # post-settlement amendments are out of scope
            (S.SETTLED, E.CANCEL),
            (S.CANCELLED, E.FIXING),  # nothing happens to a cancelled trade
            (S.MATURED, E.COUPON),
        ],
    )
    def test_forbidden_transitions(self, status, event):
        with pytest.raises(InvalidTransitionError):
            next_status(status, event)

    def test_equities_never_mature(self):
        with pytest.raises(InvalidTransitionError):
            next_status(S.SETTLED, E.MATURITY, ProductType.EQUITY)

    def test_sets(self):
        assert {S.MATURED, S.CANCELLED} == TERMINAL_STATUSES
        assert {S.PENDING, S.VALIDATED, S.CONFIRMED} == AMENDABLE_STATUSES
        assert allowed_events(S.CANCELLED) == []


def draft(**kw) -> TradeDraft:
    data = dict(
        product_type=ProductType.EQUITY,
        side=Side.BUY,
        trade_date=date(2026, 6, 1),
        settlement_date=date(2026, 6, 3),
        quantity=100,
        currency="EUR",
        price=50.0,
    )
    data.update(kw)
    return TradeDraft(**data)


def ctx(**kw) -> ValidationContext:
    data = dict(instrument=InstrumentInfo(ProductType.EQUITY, "EUR"), last_market_price=50.0)
    data.update(kw)
    return ValidationContext(**data)


def codes(result):
    return {f.code for f in result.errors}, {f.code for f in result.warnings}


class TestValidation:
    def test_clean_trade(self):
        result = validate_trade(draft(), ctx())
        assert result.ok and not result.warnings

    @pytest.mark.parametrize(
        "draft_kw,ctx_kw,expected",
        [
            ({}, {"book_exists": False}, "VAL-001"),
            ({}, {"counterparty_exists": False}, "VAL-002"),
            ({}, {"counterparty_active": False}, "VAL-003"),
            ({"side": Side.PAY_FIXED}, {}, "VAL-010"),
            ({"settlement_date": date(2026, 5, 29)}, {}, "VAL-020"),
            ({"trade_date": date(2026, 5, 30), "settlement_date": date(2026, 6, 2)}, {}, "VAL-021"),
            ({"settlement_date": date(2026, 12, 25)}, {}, "VAL-022"),
            ({"quantity": 0}, {}, "VAL-030"),
            ({"quantity": 2e9}, {}, "VAL-031"),
            ({"price": -1}, {}, "VAL-032"),
            ({}, {"instrument": None}, "VAL-040"),
            ({}, {"instrument": InstrumentInfo(ProductType.BOND, "EUR", date(2030, 1, 1))}, "VAL-041"),
            ({}, {"instrument": InstrumentInfo(ProductType.EQUITY, "EUR", active=False)}, "VAL-042"),
            ({}, {"instrument": InstrumentInfo(ProductType.EQUITY, "USD")}, "VAL-043"),
        ],
    )
    def test_blocking_rules(self, draft_kw, ctx_kw, expected):
        errors, _ = codes(validate_trade(draft(**draft_kw), ctx(**ctx_kw)))
        assert expected in errors

    def test_matured_bond(self):
        d = draft(product_type=ProductType.BOND, price=100)
        c = ctx(instrument=InstrumentInfo(ProductType.BOND, "EUR", maturity_date=date(2026, 6, 2)))
        assert "VAL-044" in codes(validate_trade(d, c))[0]

    def test_fat_finger_is_a_warning(self):
        result = validate_trade(draft(price=60.0), ctx())
        assert result.ok
        assert codes(result)[1] == {"VAL-050"}

    def test_irs_rules(self):
        bad = IrsTerms(
            start_date=date(2026, 5, 1), maturity_date=date(2026, 4, 1), fixed_rate=0.5, currency="USD"
        )
        d = draft(product_type=ProductType.IRS, side=Side.PAY_FIXED, price=None, irs_terms=bad)
        errors, _ = codes(validate_trade(d, ctx(instrument=None)))
        assert {"VAL-061", "VAL-062", "VAL-063", "VAL-064"} <= errors
        assert "VAL-040" not in errors  # IRS do not need a listed instrument

    def test_irs_off_market_warning(self):
        terms = IrsTerms(start_date=date(2026, 6, 3), maturity_date=date(2031, 6, 3), fixed_rate=0.04)
        d = draft(product_type=ProductType.IRS, side=Side.PAY_FIXED, price=None, irs_terms=terms)
        result = validate_trade(d, ctx(instrument=None, market_par_rate=0.029))
        assert result.ok and codes(result)[1] == {"VAL-065"}

    def test_missing_irs_terms(self):
        d = draft(product_type=ProductType.IRS, side=Side.PAY_FIXED, irs_terms=None)
        assert "VAL-060" in codes(validate_trade(d, ctx(instrument=None)))[0]
