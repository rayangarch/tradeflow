"""The trade lifecycle state machine.

Every change of trade status goes through :func:`next_status`. Events that do not change the
status (fixings, coupons, confirmation messages...) are still checked so that, for example, no
fixing can ever be applied to a cancelled trade.

    PENDING --VALIDATE--> VALIDATED --CONFIRM--> CONFIRMED --SETTLE--> SETTLED --MATURITY--> MATURED
       |  ^                   |                      |
       |  +------AMEND--------+----------------------+   (an amendment sends the trade back to
       |                                                   PENDING: it must be re-validated and
       +--CANCEL--> CANCELLED  (from PENDING/VALIDATED/CONFIRMED)   re-confirmed)
"""

from __future__ import annotations

from tradeflow.domain.enums import EventType, ProductType, TradeStatus

S, E = TradeStatus, EventType

TRANSITIONS: dict[TradeStatus, dict[EventType, TradeStatus]] = {
    S.PENDING: {
        E.VALIDATE: S.VALIDATED,
        E.VALIDATION_FAILED: S.PENDING,
        E.AMEND: S.PENDING,
        E.CANCEL: S.CANCELLED,
        E.FIXING: S.PENDING,
        E.COUPON: S.PENDING,
    },
    S.VALIDATED: {
        E.CONFIRMATION_SENT: S.VALIDATED,
        E.CONFIRMATION_REJECTED: S.VALIDATED,
        E.CONFIRM: S.CONFIRMED,
        E.AMEND: S.PENDING,
        E.CANCEL: S.CANCELLED,
        E.FIXING: S.VALIDATED,
        E.COUPON: S.VALIDATED,
    },
    S.CONFIRMED: {
        E.SETTLE: S.SETTLED,
        E.AMEND: S.PENDING,
        E.CANCEL: S.CANCELLED,
        E.FIXING: S.CONFIRMED,
        E.COUPON: S.CONFIRMED,
        E.MATURITY: S.MATURED,
    },
    S.SETTLED: {
        E.FIXING: S.SETTLED,
        E.COUPON: S.SETTLED,
        E.MATURITY: S.MATURED,
    },
    S.MATURED: {},
    S.CANCELLED: {},
}

TERMINAL_STATUSES = frozenset({S.MATURED, S.CANCELLED})
AMENDABLE_STATUSES = frozenset(s for s, t in TRANSITIONS.items() if E.AMEND in t)
LIVE_STATUSES = frozenset({S.PENDING, S.VALIDATED, S.CONFIRMED, S.SETTLED})


class InvalidTransitionError(ValueError):
    def __init__(self, status: TradeStatus, event: EventType):
        super().__init__(f"Event {event.value} is not allowed when trade is {status.value}")
        self.status = status
        self.event = event


def next_status(
    status: TradeStatus | str, event: EventType | str, product: ProductType | str | None = None
) -> TradeStatus:
    status, event = TradeStatus(status), EventType(event)
    if event == E.MATURITY and product is not None and ProductType(product) == ProductType.EQUITY:
        raise InvalidTransitionError(status, event)
    try:
        return TRANSITIONS[status][event]
    except KeyError:
        raise InvalidTransitionError(status, event) from None


def allowed_events(status: TradeStatus | str) -> list[EventType]:
    return list(TRANSITIONS[TradeStatus(status)])
