"""Business enumerations shared by every layer."""

from __future__ import annotations

from enum import StrEnum


class ProductType(StrEnum):
    EQUITY = "EQUITY"
    BOND = "BOND"
    IRS = "IRS"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    PAY_FIXED = "PAY_FIXED"
    RECEIVE_FIXED = "RECEIVE_FIXED"


ALLOWED_SIDES: dict[ProductType, set[Side]] = {
    ProductType.EQUITY: {Side.BUY, Side.SELL},
    ProductType.BOND: {Side.BUY, Side.SELL},
    ProductType.IRS: {Side.PAY_FIXED, Side.RECEIVE_FIXED},
}


class TradeStatus(StrEnum):
    PENDING = "PENDING"
    VALIDATED = "VALIDATED"
    CONFIRMED = "CONFIRMED"
    SETTLED = "SETTLED"
    MATURED = "MATURED"
    CANCELLED = "CANCELLED"


class EventType(StrEnum):
    NEW = "NEW"
    VALIDATE = "VALIDATE"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    CONFIRMATION_SENT = "CONFIRMATION_SENT"
    CONFIRM = "CONFIRM"
    CONFIRMATION_REJECTED = "CONFIRMATION_REJECTED"
    AMEND = "AMEND"
    CANCEL = "CANCEL"
    SETTLE = "SETTLE"
    FIXING = "FIXING"
    COUPON = "COUPON"
    MATURITY = "MATURITY"


class CashflowType(StrEnum):
    COUPON = "COUPON"  # bond coupon
    PRINCIPAL = "PRINCIPAL"  # bond redemption
    FIXED = "FIXED"  # IRS fixed leg payment
    FLOAT = "FLOAT"  # IRS floating leg payment


class CashflowStatus(StrEnum):
    PROJECTED = "PROJECTED"  # amount not yet known (floating, unfixed)
    FIXED = "FIXED"  # amount known, not yet paid
    PAID = "PAID"
    CANCELLED = "CANCELLED"


class ConfirmationStatus(StrEnum):
    SENT = "SENT"
    AFFIRMED = "AFFIRMED"
    REJECTED = "REJECTED"
    DISPUTED = "DISPUTED"
    SUPERSEDED = "SUPERSEDED"


class Direction(StrEnum):
    OUTBOUND = "OUTBOUND"
    INBOUND = "INBOUND"


class CashMovementType(StrEnum):
    SETTLEMENT = "SETTLEMENT"
    COUPON = "COUPON"
    PRINCIPAL = "PRINCIPAL"
    SWAP_PAYMENT = "SWAP_PAYMENT"


class ExceptionCategory(StrEnum):
    MISSING_FIXING = "MISSING_FIXING"
    UNCONFIRMED_AT_SETTLEMENT = "UNCONFIRMED_AT_SETTLEMENT"
    CONFIRMATION_MISMATCH = "CONFIRMATION_MISMATCH"
    CONFIRMATION_REJECTED = "CONFIRMATION_REJECTED"
    MISSING_MARKET_DATA = "MISSING_MARKET_DATA"


class DayCount(StrEnum):
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    THIRTY_360 = "30/360"
    THIRTY_E_360 = "30E/360"
    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_ACT_ICMA = "ACT/ACT-ICMA"


class BusinessDayConvention(StrEnum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


class Frequency(StrEnum):
    ANNUAL = "ANNUAL"
    SEMI_ANNUAL = "SEMI_ANNUAL"
    QUARTERLY = "QUARTERLY"
    MONTHLY = "MONTHLY"

    @property
    def months(self) -> int:
        return {"ANNUAL": 12, "SEMI_ANNUAL": 6, "QUARTERLY": 3, "MONTHLY": 1}[self.value]

    @property
    def per_year(self) -> int:
        return 12 // self.months
