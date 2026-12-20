"""Pre-trade validation rules.

Rules are pure functions over a :class:`TradeDraft` and a :class:`ValidationContext` (the
reference data the service layer looked up). *Errors* block validation; *warnings* are surfaced
to the user and recorded on the trade event, but do not block.

Each rule has a stable code (``VAL-xxx``) so that business users can refer to it, and so that
the rules can be traced back to the requirements in ``docs/business_requirements.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from tradeflow.domain.calendar import calendar_for_currency
from tradeflow.domain.enums import ALLOWED_SIDES, ProductType, Side
from tradeflow.domain.products import IrsTerms


@dataclass
class InstrumentInfo:
    instrument_type: ProductType
    currency: str
    maturity_date: date | None = None
    active: bool = True


@dataclass
class TradeDraft:
    product_type: ProductType
    side: Side
    trade_date: date
    settlement_date: date
    quantity: float
    currency: str
    price: float | None = None
    irs_terms: IrsTerms | None = None


@dataclass
class ValidationContext:
    book_exists: bool = True
    counterparty_exists: bool = True
    counterparty_active: bool = True
    instrument: InstrumentInfo | None = None
    last_market_price: float | None = None
    market_par_rate: float | None = None
    fat_finger_tolerance: float = 0.10
    max_notional: float = 1_000_000_000.0


@dataclass
class Finding:
    code: str
    message: str


@dataclass
class ValidationResult:
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": [f.__dict__ for f in self.errors],
            "warnings": [f.__dict__ for f in self.warnings],
        }


Rule = Callable[[TradeDraft, ValidationContext, ValidationResult], None]
RULES: list[Rule] = []


def rule(fn: Rule) -> Rule:
    RULES.append(fn)
    return fn


@rule
def check_reference_data(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if not ctx.book_exists:
        r.errors.append(Finding("VAL-001", "Book does not exist"))
    if not ctx.counterparty_exists:
        r.errors.append(Finding("VAL-002", "Counterparty does not exist"))
    elif not ctx.counterparty_active:
        r.errors.append(Finding("VAL-003", "Counterparty is inactive (KYC / onboarding not complete)"))


@rule
def check_side(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if d.side not in ALLOWED_SIDES[d.product_type]:
        r.errors.append(Finding("VAL-010", f"Side {d.side.value} is not valid for {d.product_type.value}"))


@rule
def check_dates(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    cal = calendar_for_currency(d.currency)
    if d.settlement_date < d.trade_date:
        r.errors.append(Finding("VAL-020", "Settlement date is before trade date"))
    if not cal.is_business_day(d.trade_date):
        r.errors.append(Finding("VAL-021", f"Trade date {d.trade_date} is not a {cal.name} business day"))
    if not cal.is_business_day(d.settlement_date):
        r.errors.append(
            Finding("VAL-022", f"Settlement date {d.settlement_date} is not a {cal.name} business day")
        )


@rule
def check_amounts(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if d.quantity <= 0:
        r.errors.append(Finding("VAL-030", "Quantity / notional must be strictly positive"))
    if d.quantity > ctx.max_notional:
        r.errors.append(
            Finding("VAL-031", f"Quantity / notional exceeds the book limit of {ctx.max_notional:,.0f}")
        )
    if d.product_type in (ProductType.EQUITY, ProductType.BOND) and (d.price is None or d.price <= 0):
        r.errors.append(Finding("VAL-032", "Price must be strictly positive"))


@rule
def check_instrument(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if d.product_type == ProductType.IRS:
        return
    inst = ctx.instrument
    if inst is None:
        r.errors.append(Finding("VAL-040", "Instrument not found"))
        return
    if inst.instrument_type != d.product_type:
        r.errors.append(
            Finding("VAL-041", f"Instrument is a {inst.instrument_type.value}, not a {d.product_type.value}")
        )
    if not inst.active:
        r.errors.append(Finding("VAL-042", "Instrument is inactive"))
    if inst.currency != d.currency:
        r.errors.append(
            Finding("VAL-043", f"Trade currency {d.currency} differs from instrument {inst.currency}")
        )
    if inst.maturity_date is not None and inst.maturity_date <= d.settlement_date:
        r.errors.append(Finding("VAL-044", "Instrument matures on or before settlement date"))


@rule
def check_fat_finger(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if d.price is None or not ctx.last_market_price:
        return
    deviation = abs(d.price / ctx.last_market_price - 1.0)
    if deviation > ctx.fat_finger_tolerance:
        r.warnings.append(
            Finding(
                "VAL-050",
                f"Price {d.price:g} deviates {deviation:.1%} from last market price "
                f"{ctx.last_market_price:g} (tolerance {ctx.fat_finger_tolerance:.0%})",
            )
        )


@rule
def check_irs(d: TradeDraft, ctx: ValidationContext, r: ValidationResult) -> None:
    if d.product_type != ProductType.IRS:
        return
    t = d.irs_terms
    if t is None:
        r.errors.append(Finding("VAL-060", "IRS terms are missing"))
        return
    if t.maturity_date <= t.start_date:
        r.errors.append(Finding("VAL-061", "Swap maturity must be after start date"))
    if t.start_date < d.trade_date:
        r.errors.append(Finding("VAL-062", "Swap start date is before trade date"))
    if not -0.05 <= t.fixed_rate <= 0.25:
        r.errors.append(
            Finding("VAL-063", f"Fixed rate {t.fixed_rate:.4%} is outside sanity bounds [-5%, 25%]")
        )
    if t.currency != d.currency:
        r.errors.append(Finding("VAL-064", "Swap currency differs from trade currency"))
    if ctx.market_par_rate is not None and abs(t.fixed_rate - ctx.market_par_rate) > 0.005:
        r.warnings.append(
            Finding(
                "VAL-065",
                f"Off-market swap: fixed rate {t.fixed_rate:.4%} vs par rate {ctx.market_par_rate:.4%} "
                "(more than 50bp apart)",
            )
        )


def validate_trade(draft: TradeDraft, ctx: ValidationContext) -> ValidationResult:
    result = ValidationResult()
    for r in RULES:
        r(draft, ctx, result)
    return result
