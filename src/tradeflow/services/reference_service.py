"""Reference (static) data: counterparties, books, instruments."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import Book, Counterparty, Instrument
from tradeflow.domain.enums import DayCount, Frequency, ProductType
from tradeflow.domain.products import BondTerms
from tradeflow.schemas import BookIn, CounterpartyIn, InstrumentIn
from tradeflow.services.errors import BusinessRuleError, ConflictError, NotFoundError


def create_counterparty(s: Session, data: CounterpartyIn) -> Counterparty:
    if s.scalar(select(Counterparty).where(Counterparty.code == data.code)):
        raise ConflictError(f"Counterparty {data.code} already exists")
    cpty = Counterparty(**data.model_dump())
    s.add(cpty)
    s.flush()
    return cpty


def create_book(s: Session, data: BookIn) -> Book:
    if s.scalar(select(Book).where(Book.code == data.code)):
        raise ConflictError(f"Book {data.code} already exists")
    book = Book(**data.model_dump())
    s.add(book)
    s.flush()
    return book


def create_instrument(s: Session, data: InstrumentIn) -> Instrument:
    if s.scalar(select(Instrument).where(Instrument.symbol == data.symbol)):
        raise ConflictError(f"Instrument {data.symbol} already exists")
    if data.instrument_type == ProductType.BOND:
        missing = [f for f in ("coupon_rate", "issue_date", "maturity_date") if getattr(data, f) is None]
        if missing:
            raise BusinessRuleError(f"Bond static data incomplete: missing {', '.join(missing)}")
        if data.maturity_date <= data.issue_date:
            raise BusinessRuleError("Bond maturity must be after issue date")
    payload = data.model_dump()
    if data.instrument_type == ProductType.BOND:
        payload["coupon_frequency"] = payload.get("coupon_frequency") or Frequency.ANNUAL.value
        payload["day_count"] = payload.get("day_count") or DayCount.ACT_ACT_ICMA.value
    inst = Instrument(**payload)
    s.add(inst)
    s.flush()
    return inst


def get_counterparty(s: Session, code: str) -> Counterparty:
    obj = s.scalar(select(Counterparty).where(Counterparty.code == code))
    if obj is None:
        raise NotFoundError("Counterparty", code)
    return obj


def get_book(s: Session, code: str) -> Book:
    obj = s.scalar(select(Book).where(Book.code == code))
    if obj is None:
        raise NotFoundError("Book", code)
    return obj


def get_instrument(s: Session, symbol: str) -> Instrument:
    obj = s.scalar(select(Instrument).where(Instrument.symbol == symbol))
    if obj is None:
        raise NotFoundError("Instrument", symbol)
    return obj


def list_counterparties(s: Session) -> list[Counterparty]:
    return list(s.scalars(select(Counterparty).order_by(Counterparty.code)))


def list_books(s: Session) -> list[Book]:
    return list(s.scalars(select(Book).order_by(Book.code)))


def list_instruments(s: Session) -> list[Instrument]:
    return list(s.scalars(select(Instrument).order_by(Instrument.symbol)))


def bond_terms(inst: Instrument) -> BondTerms:
    if inst.instrument_type != ProductType.BOND:
        raise BusinessRuleError(f"{inst.symbol} is not a bond")
    return BondTerms(
        coupon_rate=inst.coupon_rate or 0.0,
        issue_date=inst.issue_date,
        maturity_date=inst.maturity_date,
        frequency=Frequency(inst.coupon_frequency or Frequency.ANNUAL),
        day_count=DayCount(inst.day_count or DayCount.ACT_ACT_ICMA),
        currency=inst.currency,
    )
