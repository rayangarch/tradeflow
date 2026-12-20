"""Market data: closing prices, index fixings and zero curves."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import Curve, Fixing, MarketPrice
from tradeflow.domain.curve import ZeroCurve
from tradeflow.schemas import CurveIn, FixingIn, PriceIn
from tradeflow.services import reference_service as ref
from tradeflow.services.errors import BusinessRuleError


def upsert_price(s: Session, data: PriceIn) -> MarketPrice:
    inst = ref.get_instrument(s, data.symbol)
    row = s.scalar(
        select(MarketPrice).where(
            MarketPrice.instrument_id == inst.id, MarketPrice.price_date == data.price_date
        )
    )
    if row is None:
        row = MarketPrice(instrument_id=inst.id, price_date=data.price_date, price=data.price)
        s.add(row)
    else:
        row.price = data.price
    s.flush()
    return row


def upsert_fixing(s: Session, data: FixingIn) -> Fixing:
    if not -0.05 <= data.value <= 0.30:
        raise BusinessRuleError(f"Fixing {data.value} looks wrong: expected a decimal rate (0.031 = 3.1%)")
    row = s.scalar(
        select(Fixing).where(Fixing.index_name == data.index_name, Fixing.fixing_date == data.fixing_date)
    )
    if row is None:
        row = Fixing(index_name=data.index_name, fixing_date=data.fixing_date, value=data.value)
        s.add(row)
    else:
        row.value = data.value
    s.flush()
    return row


def upsert_curve(s: Session, data: CurveIn) -> Curve:
    if not data.points:
        raise BusinessRuleError("A curve needs at least one point")
    try:
        {float(k): v for k, v in data.points.items()}
    except ValueError as exc:
        raise BusinessRuleError("Curve tenors must be numbers of years, e.g. '0.5', '2', '10'") from exc
    row = s.scalar(select(Curve).where(Curve.currency == data.currency, Curve.curve_date == data.curve_date))
    if row is None:
        row = Curve(currency=data.currency, curve_date=data.curve_date, points=dict(data.points))
        s.add(row)
    else:
        row.points = dict(data.points)
    s.flush()
    return row


def last_price(s: Session, instrument_id: int, as_of: date) -> float | None:
    return s.scalar(
        select(MarketPrice.price)
        .where(MarketPrice.instrument_id == instrument_id, MarketPrice.price_date <= as_of)
        .order_by(MarketPrice.price_date.desc())
        .limit(1)
    )


def get_fixing(s: Session, index_name: str, fixing_date: date) -> float | None:
    return s.scalar(
        select(Fixing.value).where(Fixing.index_name == index_name, Fixing.fixing_date == fixing_date)
    )


def get_curve(s: Session, currency: str, as_of: date) -> ZeroCurve | None:
    """Latest curve on or before ``as_of``, re-anchored at ``as_of`` (sticky tenors)."""
    row = s.scalar(
        select(Curve)
        .where(Curve.currency == currency, Curve.curve_date <= as_of)
        .order_by(Curve.curve_date.desc())
        .limit(1)
    )
    if row is None:
        return None
    return ZeroCurve.from_points(as_of, row.points)


def list_fixings(s: Session, index_name: str | None = None) -> list[Fixing]:
    q = select(Fixing).order_by(Fixing.index_name, Fixing.fixing_date)
    if index_name:
        q = q.where(Fixing.index_name == index_name)
    return list(s.scalars(q))


def list_prices(s: Session, symbol: str | None = None) -> list[MarketPrice]:
    q = select(MarketPrice).order_by(MarketPrice.price_date)
    if symbol:
        q = q.where(MarketPrice.instrument_id == ref.get_instrument(s, symbol).id)
    return list(s.scalars(q))


def list_curves(s: Session) -> list[Curve]:
    return list(s.scalars(select(Curve).order_by(Curve.currency, Curve.curve_date)))
