"""Pydantic DTOs shared by the service layer and the REST API."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from tradeflow.domain.enums import BusinessDayConvention, DayCount, Frequency, Side


class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


# --------------------------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------------------------
class CounterpartyIn(_Base):
    code: str = Field(min_length=2, max_length=32, examples=["ACME_BANK"])
    name: str = Field(examples=["Acme Bank plc"])
    lei: str | None = Field(default=None, min_length=20, max_length=20, examples=["5493001KJTIIGC8Y1R12"])
    active: bool = True


class CounterpartyOut(CounterpartyIn):
    id: int


class BookIn(_Base):
    code: str = Field(min_length=2, max_length=32, examples=["EQ-FLOW-PAR"])
    desk: str = Field(examples=["Equity Flow"])
    base_currency: str = Field(default="EUR", min_length=3, max_length=3)
    max_notional: float = Field(default=1_000_000_000.0, gt=0)


class BookOut(BookIn):
    id: int


class InstrumentIn(_Base):
    instrument_type: Literal["EQUITY", "BOND"]
    symbol: str = Field(examples=["SAN.PA"])
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    description: str = ""
    currency: str = Field(min_length=3, max_length=3)
    active: bool = True
    coupon_rate: float | None = Field(default=None, description="Decimal, 0.03 = 3%")
    issue_date: date | None = None
    maturity_date: date | None = None
    coupon_frequency: Frequency | None = None
    day_count: DayCount | None = None


class InstrumentOut(InstrumentIn):
    id: int


# --------------------------------------------------------------------------------------------
# Trade capture
# --------------------------------------------------------------------------------------------
class _TradeInBase(_Base):
    book_code: str
    counterparty_code: str
    trade_date: date
    settlement_date: date | None = Field(default=None, description="Defaults to trade date + 2 business days")
    currency: str = Field(min_length=3, max_length=3)
    trader: str = "trader1"
    external_ref: str | None = None

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class EquityTradeIn(_TradeInBase):
    product_type: Literal["EQUITY"] = "EQUITY"
    side: Literal["BUY", "SELL"]
    symbol: str
    quantity: float = Field(description="Number of shares")
    price: float


class BondTradeIn(_TradeInBase):
    product_type: Literal["BOND"] = "BOND"
    side: Literal["BUY", "SELL"]
    symbol: str
    quantity: float = Field(description="Face amount")
    price: float = Field(description="Clean price, % of par")


class IrsTermsIn(_Base):
    start_date: date | None = Field(default=None, description="Defaults to the settlement date")
    maturity_date: date
    fixed_rate: float = Field(description="Decimal, 0.025 = 2.5%")
    float_index: str = "EURIBOR-6M"
    float_spread: float = 0.0
    fixed_frequency: Frequency = Frequency.ANNUAL
    float_frequency: Frequency = Frequency.SEMI_ANNUAL
    fixed_day_count: DayCount = DayCount.THIRTY_360
    float_day_count: DayCount = DayCount.ACT_360
    fixing_lag_days: int = 2
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING


class IrsTradeIn(_TradeInBase):
    product_type: Literal["IRS"] = "IRS"
    side: Literal["PAY_FIXED", "RECEIVE_FIXED"]
    quantity: float = Field(description="Notional")
    irs: IrsTermsIn


TradeIn = Annotated[EquityTradeIn | BondTradeIn | IrsTradeIn, Field(discriminator="product_type")]


class AmendIn(_Base):
    reason: str = Field(min_length=3)
    quantity: float | None = None
    price: float | None = None
    trade_date: date | None = None
    settlement_date: date | None = None
    counterparty_code: str | None = None
    book_code: str | None = None
    external_ref: str | None = None
    irs: dict[str, Any] | None = Field(default=None, description="Partial IRS terms to change")


class CancelIn(_Base):
    reason: str = Field(min_length=3)


class ManualConfirmIn(_Base):
    comment: str = Field(min_length=3, examples=["Affirmed by phone with counterparty ops"])


class InboundFixIn(_Base):
    raw: str = Field(description="Raw FIX message; SOH or '|' separated")


# --------------------------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------------------------
class TradeOut(_Base):
    id: int
    trade_ref: str
    external_ref: str | None
    product_type: str
    status: str
    version: int
    side: Side
    book_code: str
    counterparty_code: str
    instrument_symbol: str | None
    trade_date: date
    settlement_date: date
    quantity: float
    price: float | None
    accrued_interest: float | None
    currency: str
    economics: dict[str, Any]
    trader: str
    allowed_events: list[str]
    created_at: datetime
    updated_at: datetime


class TradeVersionOut(_Base):
    version: int
    snapshot: dict[str, Any]
    reason: str
    created_by: str
    created_at: datetime


class TradeEventOut(_Base):
    id: int
    version: int
    event_type: str
    business_date: date
    from_status: str | None
    to_status: str | None
    payload: dict[str, Any]
    created_by: str
    created_at: datetime


class CashflowOut(_Base):
    id: int
    trade_version: int
    cf_type: str
    status: str
    accrual_start: date | None
    accrual_end: date | None
    fixing_date: date | None
    payment_date: date
    index_name: str | None
    notional: float
    rate: float | None
    spread: float
    day_count_fraction: float | None
    amount: float | None
    currency: str


class ConfirmationOut(_Base):
    id: int
    trade_version: int
    direction: str
    msg_type: str
    trade_report_id: str
    seq_num: int
    status: str
    raw_message: str
    readable: str = ""
    detail: str
    created_at: datetime


class FindingOut(_Base):
    code: str
    message: str


class ValidationOut(_Base):
    trade: TradeOut
    ok: bool
    errors: list[FindingOut]
    warnings: list[FindingOut]


# --------------------------------------------------------------------------------------------
# Market data
# --------------------------------------------------------------------------------------------
class PriceIn(_Base):
    symbol: str
    price_date: date
    price: float = Field(gt=0)


class FixingIn(_Base):
    index_name: str
    fixing_date: date
    value: float = Field(description="Decimal, 0.031 = 3.1%")


class CurveIn(_Base):
    currency: str = Field(min_length=3, max_length=3)
    curve_date: date
    points: dict[str, float] = Field(description="Tenor in years -> continuously compounded zero rate")


# --------------------------------------------------------------------------------------------
# Operations / reporting
# --------------------------------------------------------------------------------------------
class ExceptionOut(_Base):
    id: int
    trade_id: int | None
    category: str
    message: str
    business_date: date
    resolved: bool
    created_at: datetime
    resolved_at: datetime | None
    resolution_comment: str | None


class ResolveIn(_Base):
    comment: str = Field(min_length=3)


class EodReportOut(_Base):
    business_date: date
    fixings_applied: int
    payments_processed: int
    settled: list[str]
    matured: list[str]
    new_exceptions: list[str]


class PositionOut(_Base):
    book: str
    product_type: str
    instrument: str
    currency: str
    quantity: float
    avg_cost: float | None
    market_price: float | None
    market_value: float
    realized_pnl: float
    unrealized_pnl: float
    carry_pnl: float
    total_pnl: float
    dv01: float | None
    trade_count: int
    warnings: list[str]


class PnlReportOut(_Base):
    as_of: date
    previous_date: date
    book: str | None
    total_pnl: dict[str, float]
    daily_pnl: dict[str, float]
    positions: list[PositionOut]
