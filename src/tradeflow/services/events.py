"""Single entry point for recording lifecycle events and moving trades through the state machine."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import OperationalException, Trade, TradeEvent
from tradeflow.domain.enums import EventType, ExceptionCategory
from tradeflow.domain.state_machine import InvalidTransitionError, next_status
from tradeflow.services.errors import ConflictError


def record_event(
    s: Session,
    trade: Trade,
    event_type: EventType,
    business_date: date,
    payload: dict[str, Any] | None = None,
    user: str = "system",
) -> TradeEvent:
    """Apply ``event_type`` to ``trade`` (state machine checked) and append it to the event log."""
    try:
        new_status = next_status(trade.status, event_type, trade.product_type)
    except InvalidTransitionError as exc:
        raise ConflictError(f"{trade.trade_ref}: {exc}") from exc
    event = TradeEvent(
        trade_id=trade.id,
        version=trade.version,
        event_type=event_type.value,
        business_date=business_date,
        from_status=trade.status,
        to_status=new_status.value,
        payload=payload or {},
        created_by=user,
    )
    trade.status = new_status.value
    s.add(event)
    s.flush()
    return event


def raise_exception(
    s: Session,
    category: ExceptionCategory,
    message: str,
    business_date: date,
    trade: Trade | None = None,
) -> OperationalException | None:
    """Open an operational exception, unless an identical one is already open (idempotent EOD)."""
    existing = s.scalar(
        select(OperationalException).where(
            OperationalException.category == category.value,
            OperationalException.trade_id == (trade.id if trade else None),
            OperationalException.message == message,
            OperationalException.resolved.is_(False),
        )
    )
    if existing is not None:
        return None
    exc = OperationalException(
        trade_id=trade.id if trade else None,
        category=category.value,
        message=message,
        business_date=business_date,
    )
    s.add(exc)
    s.flush()
    return exc
