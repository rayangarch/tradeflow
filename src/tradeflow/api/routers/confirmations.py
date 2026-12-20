from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from tradeflow.api.deps import confirmation_out, current_user, get_session, trade_out
from tradeflow.db.models import Confirmation
from tradeflow.domain.enums import Direction
from tradeflow.fix.builder import build_trade_capture_report_ack
from tradeflow.fix.message import FixMessage
from tradeflow.schemas import ConfirmationOut, InboundFixIn, ManualConfirmIn, TradeOut
from tradeflow.services import confirmation_service as cs
from tradeflow.services.errors import NotFoundError

router = APIRouter(tags=["Confirmations (FIX)"])


@router.post(
    "/trades/{key}/confirmations",
    response_model=ConfirmationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Send a FIX TradeCaptureReport (35=AE) to the counterparty",
)
def send(
    key: str,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    return confirmation_out(cs.send_confirmation(s, key, user=user, business_date=business_date))


@router.get("/trades/{key}/confirmations", response_model=list[ConfirmationOut])
def list_for_trade(key: str, s: Session = Depends(get_session)):
    return [confirmation_out(c) for c in cs.list_confirmations(s, key)]


@router.post(
    "/trades/{key}/confirm-manually",
    response_model=TradeOut,
    summary="Confirm outside FIX (phone / paper affirmation), with mandatory comment",
)
def confirm_manually(
    key: str,
    body: ManualConfirmIn,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
    user: str = Depends(current_user),
):
    return trade_out(cs.manual_confirm(s, key, body.comment, user=user, business_date=business_date))


@router.post(
    "/confirmations/inbound",
    response_model=ConfirmationOut,
    summary="Receive a FIX TradeCaptureReportAck (35=AR) from the counterparty",
)
def inbound(
    body: InboundFixIn,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
):
    return confirmation_out(cs.process_inbound(s, body.raw, business_date=business_date))


class SimulatedAckIn(BaseModel):
    trade_report_id: str
    accepted: bool = True
    reject_reason: str | None = None
    override_qty: float | None = None
    override_px: float | None = None


@router.post(
    "/simulator/counterparty-ack",
    response_model=ConfirmationOut,
    tags=["Simulator"],
    summary="Demo helper: make the counterparty answer one of our reports",
)
def simulate_ack(
    body: SimulatedAckIn,
    business_date: date | None = Query(default=None),
    s: Session = Depends(get_session),
):
    outbound = s.scalar(
        select(Confirmation).where(
            Confirmation.trade_report_id == body.trade_report_id,
            Confirmation.direction == Direction.OUTBOUND.value,
        )
    )
    if outbound is None:
        raise NotFoundError("Outbound confirmation", body.trade_report_id)
    ack = build_trade_capture_report_ack(
        FixMessage.decode(outbound.raw_message),
        accepted=body.accepted,
        reject_reason=body.reject_reason,
        override_qty=body.override_qty,
        override_px=body.override_px,
    )
    return confirmation_out(cs.process_inbound(s, ack.encode(), business_date=business_date))
