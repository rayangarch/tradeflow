from __future__ import annotations

from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from tradeflow.api.deps import current_user, get_session
from tradeflow.schemas import EodReportOut, ExceptionOut, PnlReportOut, PositionOut, ResolveIn
from tradeflow.services import lifecycle_service as lc
from tradeflow.services import pnl_service as pnl

router = APIRouter(tags=["Operations & reporting"])


@router.post(
    "/eod/run", response_model=EodReportOut, summary="Run the end-of-day batch for one business date"
)
def run_eod(as_of: date, s: Session = Depends(get_session), user: str = Depends(current_user)):
    return asdict(lc.run_eod(s, as_of, user=user))


@router.post(
    "/eod/run-range",
    response_model=list[EodReportOut],
    summary="Run the EOD batch for every business day in a range",
)
def run_eod_range(
    start: date, end: date, s: Session = Depends(get_session), user: str = Depends(current_user)
):
    return [asdict(r) for r in lc.run_eod_range(s, start, end, user=user)]


@router.get("/exceptions", response_model=list[ExceptionOut], summary="Operational exceptions (breaks)")
def exceptions(
    resolved: bool | None = Query(
        default=False, description="false = open only, true = resolved only, omit = all"
    ),
    s: Session = Depends(get_session),
):
    return lc.list_exceptions(s, resolved=resolved)


@router.post("/exceptions/{exception_id}/resolve", response_model=ExceptionOut)
def resolve(exception_id: int, body: ResolveIn, s: Session = Depends(get_session)):
    return lc.resolve_exception(s, exception_id, body.comment)


@router.get("/positions", response_model=list[PositionOut], summary="Positions with P&L breakdown")
def positions(as_of: date, book: str | None = None, s: Session = Depends(get_session)):
    return [asdict(r) for r in pnl.positions(s, as_of, book)]


@router.get(
    "/pnl", response_model=PnlReportOut, summary="P&L report: total and daily (vs previous business day)"
)
def pnl_report(as_of: date, book: str | None = None, s: Session = Depends(get_session)):
    return asdict(pnl.pnl_report(s, as_of, book))
