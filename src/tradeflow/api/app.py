"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from tradeflow import __version__
from tradeflow.api.routers import confirmations, market_data, operations, reference, trades
from tradeflow.config import settings
from tradeflow.db.base import init_db, make_engine, make_session_factory
from tradeflow.services.errors import TradeFlowError

DESCRIPTION = """
**TradeFlow** is a mini front-to-back trade lifecycle system for cash equities, fixed-rate bonds
and vanilla interest rate swaps.

Typical flow: **capture** a trade → **validate** it → **send a FIX confirmation** → receive the
counterparty **acknowledgement** (or use the simulator) → run the **end-of-day batch** (fixings,
settlement, coupons, maturities) → read **positions and P&L**.

Every state change is checked by a state machine and recorded in an append-only event log.
Pass an `X-User` header to set the acting user in the audit trail.
"""


def create_app(database_url: str | None = None) -> FastAPI:
    app = FastAPI(
        title="TradeFlow — Trade Lifecycle API",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=[
            {"name": "Trades", "description": "Capture, validate, amend, cancel; audit trail"},
            {"name": "Confirmations (FIX)", "description": "FIX 4.4 TradeCaptureReport workflow"},
            {"name": "Simulator", "description": "Play the counterparty for demos"},
            {"name": "Market data", "description": "Prices, fixings, curves"},
            {"name": "Operations & reporting", "description": "EOD batch, exceptions, positions, P&L"},
            {"name": "Reference data", "description": "Counterparties, books, instruments"},
        ],
    )
    engine = make_engine(database_url or settings.database_url)
    init_db(engine)
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    @app.exception_handler(TradeFlowError)
    async def _business_error(_: Request, exc: TradeFlowError):
        return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message})

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/docs")

    @app.get("/health", tags=["Reference data"])
    def health():
        return {"status": "ok", "version": __version__}

    for module in (trades, confirmations, market_data, operations, reference):
        app.include_router(module.router)
    return app
