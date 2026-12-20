from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tradeflow.api.deps import get_session
from tradeflow.schemas import CurveIn, FixingIn, PriceIn
from tradeflow.services import market_data_service as md

router = APIRouter(prefix="/market-data", tags=["Market data"])


@router.post("/prices", response_model=list[PriceIn], summary="Upload closing prices (upsert)")
def upload_prices(body: list[PriceIn], s: Session = Depends(get_session)):
    for p in body:
        md.upsert_price(s, p)
    return body


@router.get("/prices", response_model=list[PriceIn])
def get_prices(symbol: str | None = None, s: Session = Depends(get_session)):
    return [
        PriceIn(symbol=p.instrument.symbol, price_date=p.price_date, price=p.price)
        for p in md.list_prices(s, symbol)
    ]


@router.post("/fixings", response_model=list[FixingIn], summary="Upload index fixings (upsert)")
def upload_fixings(body: list[FixingIn], s: Session = Depends(get_session)):
    for f in body:
        md.upsert_fixing(s, f)
    return body


@router.get("/fixings", response_model=list[FixingIn])
def get_fixings(index_name: str | None = None, s: Session = Depends(get_session)):
    return md.list_fixings(s, index_name)


@router.post("/curves", response_model=CurveIn, summary="Upload a zero curve (upsert)")
def upload_curve(body: CurveIn, s: Session = Depends(get_session)):
    md.upsert_curve(s, body)
    return body


@router.get("/curves", response_model=list[CurveIn])
def get_curves(s: Session = Depends(get_session)):
    return md.list_curves(s)
