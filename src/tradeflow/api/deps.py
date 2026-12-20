from __future__ import annotations

from collections.abc import Iterator

from fastapi import Header, Request
from sqlalchemy.orm import Session

from tradeflow.config import settings
from tradeflow.db.models import Confirmation, Trade
from tradeflow.fix.message import FixMessage
from tradeflow.schemas import ConfirmationOut, TradeOut
from tradeflow.services.trade_service import allowed_actions


def get_session(request: Request) -> Iterator[Session]:
    """One database transaction per HTTP request: commit on success, rollback on error."""
    session: Session = request.app.state.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def current_user(x_user: str | None = Header(default=None, description="Acting user (audit trail)")) -> str:
    return x_user or settings.default_user


def trade_out(trade: Trade) -> TradeOut:
    return TradeOut(
        id=trade.id,
        trade_ref=trade.trade_ref,
        external_ref=trade.external_ref,
        product_type=trade.product_type,
        status=trade.status,
        version=trade.version,
        side=trade.side,
        book_code=trade.book.code,
        counterparty_code=trade.counterparty.code,
        instrument_symbol=trade.instrument.symbol if trade.instrument else None,
        trade_date=trade.trade_date,
        settlement_date=trade.settlement_date,
        quantity=trade.quantity,
        price=trade.price,
        accrued_interest=trade.accrued_interest,
        currency=trade.currency,
        economics=trade.economics,
        trader=trade.trader,
        allowed_events=allowed_actions(trade),
        created_at=trade.created_at,
        updated_at=trade.updated_at,
    )


def confirmation_out(conf: Confirmation) -> ConfirmationOut:
    out = ConfirmationOut.model_validate(conf)
    out.raw_message = conf.raw_message.replace("\x01", "|")
    out.readable = FixMessage.decode(conf.raw_message).pretty()
    return out
