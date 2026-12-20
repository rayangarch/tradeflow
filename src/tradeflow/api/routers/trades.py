from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Body, Depends, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from tradeflow.api.deps import current_user, get_session, trade_out
from tradeflow.schemas import (
    AmendIn,
    CancelIn,
    CashflowOut,
    FindingOut,
    TradeEventOut,
    TradeIn,
    TradeOut,
    TradeVersionOut,
    ValidationOut,
)
from tradeflow.services import trade_service as ts

router = APIRouter(prefix="/trades", tags=["Trades"])


@router.post("", response_model=TradeOut, status_code=status.HTTP_201_CREATED, summary="Capture a new trade")
def capture(
    body: TradeIn = Body(...),
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    return trade_out(ts.capture_trade(s, body, user=user, business_date=business_date))


@router.get("", response_model=list[TradeOut], summary="Search trades")
def search(
    status_: str | None = Query(default=None, alias="status"),
    product_type: str | None = None,
    book: str | None = None,
    limit: int = Query(default=200, le=1000),
    offset: int = 0,
    s: Session = Depends(get_session),
):
    trades = ts.list_trades(
        s, status=status_, product_type=product_type, book_code=book, limit=limit, offset=offset
    )
    return [trade_out(t) for t in trades]


@router.get("/{key}", response_model=TradeOut, summary="Get a trade by id or reference (TF-000001)")
def get(key: str, s: Session = Depends(get_session)):
    return trade_out(ts.get_trade(s, key))


@router.post(
    "/{key}/validate",
    response_model=ValidationOut,
    responses={422: {"model": ValidationOut, "description": "Validation failed (trade stays PENDING)"}},
    summary="Run pre-trade validation rules",
)
def validate(
    key: str,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    trade, result = ts.validate(s, key, user=user, business_date=business_date)
    out = ValidationOut(
        trade=trade_out(trade),
        ok=result.ok,
        errors=[FindingOut(**f.__dict__) for f in result.errors],
        warnings=[FindingOut(**f.__dict__) for f in result.warnings],
    )
    if result.ok:
        return out
    return JSONResponse(status_code=422, content=out.model_dump(mode="json"))


@router.post("/{key}/amend", response_model=TradeOut, summary="Amend a trade (new version)")
def amend(
    key: str,
    body: AmendIn,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    return trade_out(ts.amend(s, key, body, user=user, business_date=business_date))


@router.post("/{key}/cancel", response_model=TradeOut, summary="Cancel a trade")
def cancel(
    key: str,
    body: CancelIn,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    return trade_out(ts.cancel(s, key, body.reason, user=user, business_date=business_date))


@router.get("/{key}/events", response_model=list[TradeEventOut], summary="Lifecycle event log (audit trail)")
def events(key: str, s: Session = Depends(get_session)):
    return ts.get_trade(s, key).events


@router.get("/{key}/versions", response_model=list[TradeVersionOut], summary="All versions of the trade")
def versions(key: str, s: Session = Depends(get_session)):
    return ts.get_trade(s, key).versions


@router.get("/{key}/cashflows", response_model=list[CashflowOut], summary="Cashflow schedule")
def cashflows(key: str, include_cancelled: bool = False, s: Session = Depends(get_session)):
    flows = ts.get_trade(s, key).cashflows
    return [cf for cf in flows if include_cancelled or cf.status != "CANCELLED"]
