"""Deterministic sample data. All entities are fictional."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.db.models import Counterparty
from tradeflow.domain.calendar import TARGET
from tradeflow.schemas import BookIn, CounterpartyIn, CurveIn, FixingIn, InstrumentIn, PriceIn
from tradeflow.services import market_data_service as md
from tradeflow.services import reference_service as ref

COUNTERPARTIES = [
    CounterpartyIn(code="NORDHAVEN", name="Nordhaven Bank AG", lei="529900NORDHAVEN00001"),
    CounterpartyIn(code="ATLAS_AM", name="Atlas Asset Management SA", lei="969500ATLASAM0000002"),
    CounterpartyIn(code="BLUEPEAK", name="Bluepeak Capital LLP", lei="213800BLUEPEAK000003"),
    CounterpartyIn(
        code="OLDFIELD", name="Oldfield Fund (offboarded)", lei="549300OLDFIELD000004", active=False
    ),
]

BOOKS = [
    BookIn(code="EQ-FLOW-PAR", desk="Equity Flow Trading", base_currency="EUR", max_notional=50_000_000),
    BookIn(code="FI-CREDIT-PAR", desk="Credit Trading", base_currency="EUR", max_notional=250_000_000),
    BookIn(code="RATES-EUR-PAR", desk="EUR Rates Trading", base_currency="EUR", max_notional=1_000_000_000),
]

INSTRUMENTS = [
    InstrumentIn(
        instrument_type="EQUITY",
        symbol="AURA",
        isin="FR00AURA0001",
        description="Aurora Systems SA",
        currency="EUR",
    ),
    InstrumentIn(
        instrument_type="EQUITY",
        symbol="HELIO",
        isin="DE00HELIO002",
        description="Helio Energy SE",
        currency="EUR",
    ),
    InstrumentIn(
        instrument_type="BOND",
        symbol="VRDN-4.25-2028",
        isin="XS0VRDN42528",
        description="Verdana Logistics 4.25% 30/09/2028",
        currency="EUR",
        coupon_rate=0.0425,
        issue_date=date(2023, 9, 30),
        maturity_date=date(2028, 9, 30),
        coupon_frequency="SEMI_ANNUAL",
        day_count="ACT/ACT-ICMA",
    ),
    InstrumentIn(
        instrument_type="BOND",
        symbol="EURL-3.0-2031",
        isin="EU0EURL30031",
        description="Euroland Treasury 3.00% 15/03/2031",
        currency="EUR",
        coupon_rate=0.03,
        issue_date=date(2021, 3, 15),
        maturity_date=date(2031, 3, 15),
        coupon_frequency="ANNUAL",
        day_count="ACT/ACT-ICMA",
    ),
]

_START_PRICES = {"AURA": 50.0, "HELIO": 30.0, "VRDN-4.25-2028": 101.8, "EURL-3.0-2031": 99.6}
_VOLS = {"AURA": 0.018, "HELIO": 0.022, "VRDN-4.25-2028": 0.0012, "EURL-3.0-2031": 0.0018}
_BASE_CURVE = {"0.5": 0.0210, "1": 0.0215, "2": 0.0225, "5": 0.0245, "10": 0.0270, "30": 0.0290}


def seed_reference_data(s: Session) -> bool:
    """Create the sample counterparties, books and instruments. Returns False if already seeded."""
    if s.scalar(select(Counterparty).limit(1)) is not None:
        return False
    for c in COUNTERPARTIES:
        ref.create_counterparty(s, c)
    for b in BOOKS:
        ref.create_book(s, b)
    for i in INSTRUMENTS:
        ref.create_instrument(s, i)
    return True


def business_days(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if TARGET.is_business_day(d):
            days.append(d)
        d += timedelta(days=1)
    return days


def seed_market_data(
    s: Session,
    start: date = date(2026, 1, 2),
    end: date = date(2026, 12, 31),
    *,
    skip_fixing_dates: tuple[date, ...] = (),
    seed: int = 42,
) -> None:
    """Random-walk closing prices, daily EURIBOR fixings and weekly zero curves."""
    rng = random.Random(seed)
    prices = dict(_START_PRICES)
    euribor_6m = 0.0205
    shift = 0.0
    for d in business_days(start, end):
        for symbol, px in prices.items():
            px *= math.exp(_VOLS[symbol] * rng.gauss(0, 1))
            prices[symbol] = px
            md.upsert_price(s, PriceIn(symbol=symbol, price_date=d, price=round(px, 4)))

        euribor_6m = max(0.0, euribor_6m + rng.gauss(0, 0.0003))
        if d not in skip_fixing_dates:
            md.upsert_fixing(s, FixingIn(index_name="EURIBOR-6M", fixing_date=d, value=round(euribor_6m, 5)))
            md.upsert_fixing(
                s, FixingIn(index_name="EURIBOR-3M", fixing_date=d, value=round(euribor_6m - 0.0008, 5))
            )

        shift += rng.gauss(0, 0.0003)
        if d == start or d.weekday() == 0:  # weekly curve snapshots
            points = {k: round(v + shift, 6) for k, v in _BASE_CURVE.items()}
            md.upsert_curve(s, CurveIn(currency="EUR", curve_date=d, points=points))
