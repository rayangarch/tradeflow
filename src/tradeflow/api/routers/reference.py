from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from tradeflow.api.deps import get_session
from tradeflow.schemas import BookIn, BookOut, CounterpartyIn, CounterpartyOut, InstrumentIn, InstrumentOut
from tradeflow.services import reference_service as ref

router = APIRouter(tags=["Reference data"])


@router.post("/counterparties", response_model=CounterpartyOut, status_code=status.HTTP_201_CREATED)
def create_counterparty(body: CounterpartyIn, s: Session = Depends(get_session)):
    return ref.create_counterparty(s, body)


@router.get("/counterparties", response_model=list[CounterpartyOut])
def list_counterparties(s: Session = Depends(get_session)):
    return ref.list_counterparties(s)


@router.post("/books", response_model=BookOut, status_code=status.HTTP_201_CREATED)
def create_book(body: BookIn, s: Session = Depends(get_session)):
    return ref.create_book(s, body)


@router.get("/books", response_model=list[BookOut])
def list_books(s: Session = Depends(get_session)):
    return ref.list_books(s)


@router.post("/instruments", response_model=InstrumentOut, status_code=status.HTTP_201_CREATED)
def create_instrument(body: InstrumentIn, s: Session = Depends(get_session)):
    return ref.create_instrument(s, body)


@router.get("/instruments", response_model=list[InstrumentOut])
def list_instruments(s: Session = Depends(get_session)):
    return ref.list_instruments(s)
