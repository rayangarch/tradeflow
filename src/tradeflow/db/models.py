"""ORM models. See docs/data_model.md for the entity-relationship diagram."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tradeflow.db.base import Base


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# --------------------------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------------------------
class Counterparty(Base):
    __tablename__ = "counterparties"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    lei: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Book(Base):
    __tablename__ = "books"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    desk: Mapped[str] = mapped_column(String(64))
    base_currency: Mapped[str] = mapped_column(String(3), default="EUR")
    max_notional: Mapped[float] = mapped_column(Float, default=1_000_000_000.0)


class Instrument(Base):
    """Listed instruments (equities and bonds). IRS are OTC and carry their terms on the trade."""

    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_type: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    isin: Mapped[str | None] = mapped_column(String(12), unique=True)
    description: Mapped[str] = mapped_column(String(128), default="")
    currency: Mapped[str] = mapped_column(String(3))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # bond static data
    coupon_rate: Mapped[float | None] = mapped_column(Float)
    issue_date: Mapped[date | None] = mapped_column(Date)
    maturity_date: Mapped[date | None] = mapped_column(Date)
    coupon_frequency: Mapped[str | None] = mapped_column(String(16))
    day_count: Mapped[str | None] = mapped_column(String(16))


# --------------------------------------------------------------------------------------------
# Trades
# --------------------------------------------------------------------------------------------
class Trade(Base):
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_ref: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    external_ref: Mapped[str | None] = mapped_column(String(64))
    product_type: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    side: Mapped[str] = mapped_column(String(16))
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    counterparty_id: Mapped[int] = mapped_column(ForeignKey("counterparties.id"))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    settlement_date: Mapped[date] = mapped_column(Date)
    quantity: Mapped[float] = mapped_column(Float)  # shares / bond face / swap notional
    price: Mapped[float | None] = mapped_column(Float)  # equity price / bond clean price (% of par)
    accrued_interest: Mapped[float | None] = mapped_column(Float)  # bond: accrued at settlement, % of par
    currency: Mapped[str] = mapped_column(String(3))
    economics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # IRS terms
    trader: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    book: Mapped[Book] = relationship()
    counterparty: Mapped[Counterparty] = relationship()
    instrument: Mapped[Instrument | None] = relationship()
    versions: Mapped[list[TradeVersion]] = relationship(
        back_populates="trade", order_by="TradeVersion.version", cascade="all, delete-orphan"
    )
    events: Mapped[list[TradeEvent]] = relationship(
        back_populates="trade", order_by="TradeEvent.id", cascade="all, delete-orphan"
    )
    cashflows: Mapped[list[Cashflow]] = relationship(
        back_populates="trade", order_by="Cashflow.payment_date", cascade="all, delete-orphan"
    )
    confirmations: Mapped[list[Confirmation]] = relationship(
        back_populates="trade", order_by="Confirmation.id", cascade="all, delete-orphan"
    )


class TradeVersion(Base):
    """Immutable snapshot of the trade economics, one row per version (full audit trail)."""

    __tablename__ = "trade_versions"
    __table_args__ = (UniqueConstraint("trade_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(256), default="")
    created_by: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    trade: Mapped[Trade] = relationship(back_populates="versions")


class TradeEvent(Base):
    """Append-only lifecycle event log."""

    __tablename__ = "trade_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    business_date: Mapped[date] = mapped_column(Date)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str | None] = mapped_column(String(16))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    trade: Mapped[Trade] = relationship(back_populates="events")


class Cashflow(Base):
    __tablename__ = "cashflows"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    trade_version: Mapped[int] = mapped_column(Integer)
    cf_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    accrual_start: Mapped[date | None] = mapped_column(Date)
    accrual_end: Mapped[date | None] = mapped_column(Date)
    fixing_date: Mapped[date | None] = mapped_column(Date, index=True)
    payment_date: Mapped[date] = mapped_column(Date, index=True)
    index_name: Mapped[str | None] = mapped_column(String(32))
    notional: Mapped[float] = mapped_column(Float)
    rate: Mapped[float | None] = mapped_column(Float)
    spread: Mapped[float] = mapped_column(Float, default=0.0)
    day_count_fraction: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3))

    trade: Mapped[Trade] = relationship(back_populates="cashflows")


class Confirmation(Base):
    __tablename__ = "confirmations"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    trade_version: Mapped[int] = mapped_column(Integer)
    direction: Mapped[str] = mapped_column(String(8))
    msg_type: Mapped[str] = mapped_column(String(4))
    trade_report_id: Mapped[str] = mapped_column(String(64), index=True)
    seq_num: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    raw_message: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    trade: Mapped[Trade] = relationship(back_populates="confirmations")


# --------------------------------------------------------------------------------------------
# Market data
# --------------------------------------------------------------------------------------------
class MarketPrice(Base):
    __tablename__ = "market_prices"
    __table_args__ = (UniqueConstraint("instrument_id", "price_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    price_date: Mapped[date] = mapped_column(Date)
    price: Mapped[float] = mapped_column(Float)

    instrument: Mapped[Instrument] = relationship()


class Fixing(Base):
    __tablename__ = "fixings"
    __table_args__ = (UniqueConstraint("index_name", "fixing_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    index_name: Mapped[str] = mapped_column(String(32), index=True)
    fixing_date: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)


class Curve(Base):
    __tablename__ = "curves"
    __table_args__ = (UniqueConstraint("currency", "curve_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(3))
    curve_date: Mapped[date] = mapped_column(Date)
    points: Mapped[dict[str, float]] = mapped_column(JSON)  # tenor in years (str) -> zero rate


# --------------------------------------------------------------------------------------------
# Operations
# --------------------------------------------------------------------------------------------
class CashMovement(Base):
    __tablename__ = "cash_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    cashflow_id: Mapped[int | None] = mapped_column(ForeignKey("cashflows.id"))
    movement_type: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[float] = mapped_column(Float)
    value_date: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OperationalException(Base):
    """Breaks raised by the system for operations to investigate (exception management)."""

    __tablename__ = "exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"), index=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    message: Mapped[str] = mapped_column(String(512))
    business_date: Mapped[date] = mapped_column(Date)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    resolution_comment: Mapped[str | None] = mapped_column(String(512))
