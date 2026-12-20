from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from tradeflow.api.app import create_app
from tradeflow.db.base import init_db, make_engine, make_session_factory
from tradeflow.schemas import BondTradeIn, EquityTradeIn, IrsTermsIn, IrsTradeIn
from tradeflow.seed import seed_market_data, seed_reference_data


@pytest.fixture(scope="session")
def seeded_template():
    """Market data generation is the slow part: build it once and copy rows per test."""
    engine = make_engine("sqlite://")
    init_db(engine)
    factory = make_session_factory(engine)
    with factory() as s:
        seed_reference_data(s)
        seed_market_data(s, start=date(2026, 1, 2), end=date(2026, 12, 31))
        s.commit()
    return engine


def _copy_db(template_engine):
    engine = make_engine("sqlite://")
    init_db(engine)
    src = template_engine.raw_connection()
    dst = engine.raw_connection()
    try:
        src.driver_connection.backup(dst.driver_connection)
    finally:
        src.close()
        dst.close()
    return engine


@pytest.fixture
def factory(seeded_template):
    return make_session_factory(_copy_db(seeded_template))


@pytest.fixture
def session(factory):
    s = factory()
    yield s
    s.rollback()
    s.close()


@pytest.fixture
def empty_session():
    engine = make_engine("sqlite://")
    init_db(engine)
    s = make_session_factory(engine)()
    yield s
    s.close()


@pytest.fixture
def client(seeded_template):
    app = create_app("sqlite://")
    src = seeded_template.raw_connection()
    dst = app.state.engine.raw_connection()
    try:
        src.driver_connection.backup(dst.driver_connection)
    finally:
        src.close()
        dst.close()
    with TestClient(app) as c:
        yield c


# ---- payload factories ------------------------------------------------------------------------
def equity(**kw) -> EquityTradeIn:
    data = dict(
        side="BUY",
        symbol="AURA",
        quantity=1_000,
        price=56.6,
        trade_date=date(2026, 6, 1),
        book_code="EQ-FLOW-PAR",
        counterparty_code="ATLAS_AM",
        currency="EUR",
    )
    data.update(kw)
    return EquityTradeIn(**data)


def bond(**kw) -> BondTradeIn:
    data = dict(
        side="BUY",
        symbol="VRDN-4.25-2028",
        quantity=1_000_000,
        price=101.55,
        trade_date=date(2026, 6, 3),
        book_code="FI-CREDIT-PAR",
        counterparty_code="NORDHAVEN",
        currency="EUR",
    )
    data.update(kw)
    return BondTradeIn(**data)


def irs(fixed_rate: float = 0.029, **kw) -> IrsTradeIn:
    data = dict(
        side="PAY_FIXED",
        quantity=10_000_000,
        trade_date=date(2026, 6, 5),
        book_code="RATES-EUR-PAR",
        counterparty_code="BLUEPEAK",
        currency="EUR",
        irs=IrsTermsIn(maturity_date=date(2031, 6, 9), fixed_rate=fixed_rate),
    )
    data.update(kw)
    return IrsTradeIn(**data)
