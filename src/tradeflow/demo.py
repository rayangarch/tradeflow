"""End-to-end business scenario, runnable with ``tradeflow demo``.

Six months of a small trading floor on an in-memory database, in chronological order: each
business day, trades are booked and confirmed, then the end-of-day batch runs.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tradeflow.db.base import init_db, make_engine, make_session_factory, session_scope
from tradeflow.db.models import Confirmation
from tradeflow.domain.calendar import TARGET
from tradeflow.fix.builder import build_trade_capture_report_ack
from tradeflow.fix.message import FixMessage
from tradeflow.schemas import AmendIn, BondTradeIn, EquityTradeIn, FixingIn, IrsTermsIn, IrsTradeIn
from tradeflow.seed import seed_market_data, seed_reference_data
from tradeflow.services import confirmation_service as cs
from tradeflow.services import lifecycle_service as lc
from tradeflow.services import market_data_service as md
from tradeflow.services import pnl_service as pnl
from tradeflow.services import trade_service as ts

START = date(2026, 6, 1)
AS_OF = date(2026, 12, 18)
MISSING_FIXING_DATE = date(2026, 12, 7)


def h(title: str) -> None:
    print(f"\n{'=' * 100}\n  {title}\n{'=' * 100}")


def step(text: str) -> None:
    print(f"  > {text}")


class Desk:
    """Drives the clock: everything booked on day D happens before the EOD batch of day D."""

    def __init__(self, factory: sessionmaker[Session]):
        self.factory = factory
        self.today = START
        self.eod_done_until = START - timedelta(days=1)
        self.eod_reports: list[lc.EodReport] = []

    def go_to(self, d: date) -> None:
        """Close every business day before ``d`` and make ``d`` the current business date."""
        with session_scope(self.factory) as s:
            end = d - timedelta(days=1)
            if end > self.eod_done_until:
                reports = lc.run_eod_range(s, self.eod_done_until + timedelta(days=1), end)
                self.eod_reports.extend(reports)
                for r in reports:
                    for msg in r.new_exceptions:
                        step(f"[EOD {r.business_date}] EXCEPTION {msg}")
                    for ref in r.settled:
                        step(f"[EOD {r.business_date}] {ref} settled")
                    if r.payments_processed:
                        step(f"[EOD {r.business_date}] {r.payments_processed} payment(s) processed")
                self.eod_done_until = end
        self.today = d

    def counterparty_answers(
        self, s: Session, report_id: str, *, accepted: bool = True, px: float | None = None
    ):
        outbound = s.scalar(select(Confirmation).where(Confirmation.trade_report_id == report_id))
        ack = build_trade_capture_report_ack(
            FixMessage.decode(outbound.raw_message),
            accepted=accepted,
            override_px=px,
            reject_reason="Unknown trade",
        )
        return cs.process_inbound(s, ack.encode(), business_date=self.today)

    def book_and_confirm(self, payload) -> str:
        with session_scope(self.factory) as s:
            trade = ts.capture_trade(s, payload, user="trader1", business_date=self.today)
            _, result = ts.validate(s, trade.trade_ref, business_date=self.today, user="middle-office")
            for w in result.warnings:
                step(f"{trade.trade_ref} warning {w.code}: {w.message}")
            conf = cs.send_confirmation(s, trade.trade_ref, business_date=self.today)
            self.counterparty_answers(s, conf.trade_report_id)
            step(f"{self.today} {trade.trade_ref} booked, validated, FIX-confirmed -> {trade.status}")
            return trade.trade_ref


def run(database_url: str = "sqlite://") -> None:
    engine = make_engine(database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    desk = Desk(factory)

    h("1. Reference and market data")
    with session_scope(factory) as s:
        seed_reference_data(s)
        seed_market_data(s, skip_fixing_dates=(MISSING_FIXING_DATE,))
    step("4 counterparties, 3 books, 2 equities, 2 bonds; 2026 prices, EURIBOR fixings and EUR curves loaded")
    step(f"The EURIBOR-6M fixing of {MISSING_FIXING_DATE} is deliberately missing (exception handling)")

    h("2. Equity flow: buy AURA")
    buy = desk.book_and_confirm(
        EquityTradeIn(
            side="BUY",
            symbol="AURA",
            quantity=10_000,
            price=56.60,
            trade_date=desk.today,
            book_code="EQ-FLOW-PAR",
            counterparty_code="ATLAS_AM",
            currency="EUR",
        )
    )

    h("3. Bond trade with a confirmation break")
    desk.go_to(date(2026, 6, 3))
    with session_scope(factory) as s:
        bond = ts.capture_trade(
            s,
            BondTradeIn(
                side="BUY",
                symbol="VRDN-4.25-2028",
                quantity=5_000_000,
                price=101.55,
                trade_date=desk.today,
                book_code="FI-CREDIT-PAR",
                counterparty_code="NORDHAVEN",
                currency="EUR",
            ),
            business_date=desk.today,
        )
        ts.validate(s, bond.trade_ref, business_date=desk.today)
        step(f"{bond.trade_ref} captured, accrued interest at settlement {bond.accrued_interest:.5f} pts")
        conf = cs.send_confirmation(s, bond.trade_ref, business_date=desk.today)
        step(f"FIX out: {conf.raw_message.replace(chr(1), '|')[:140]}...")
        inbound = desk.counterparty_answers(s, conf.trade_report_id, px=101.50)
        step(f"Counterparty booked 101.50 -> confirmation {inbound.status} ({inbound.detail})")
    desk.go_to(date(2026, 6, 4))
    with session_scope(factory) as s:
        exc = lc.list_exceptions(s)[-1]
        step(f"Exception #{exc.id} [{exc.category}] {exc.message}")
        lc.resolve_exception(s, exc.id, "Counterparty corrected its booking to 101.55 after a call")
        conf = cs.send_confirmation(s, bond.trade_ref, business_date=desk.today)
        desk.counterparty_answers(s, conf.trade_report_id)
        status = ts.get_trade(s, bond.trade_ref).status
        step(f"Re-sent as {conf.trade_report_id} (Replace, 487=2), affirmed -> {status}")

    h("4. Interest rate swap, amended after confirmation")
    desk.go_to(date(2026, 6, 5))
    irs = desk.book_and_confirm(
        IrsTradeIn(
            side="PAY_FIXED",
            quantity=25_000_000,
            trade_date=desk.today,
            book_code="RATES-EUR-PAR",
            counterparty_code="BLUEPEAK",
            currency="EUR",
            irs=IrsTermsIn(maturity_date=date(2031, 6, 9), fixed_rate=0.0290, float_index="EURIBOR-6M"),
        )
    )
    desk.go_to(date(2026, 6, 8))
    with session_scope(factory) as s:
        t = ts.amend(
            s,
            irs,
            AmendIn(reason="Client increased size by phone", quantity=30_000_000),
            user="trader1",
            business_date=desk.today,
        )
        step(f"{t.trade_ref} amended to v{t.version}: status back to {t.status}, cashflows regenerated")
        ts.validate(s, irs, business_date=desk.today)
        conf = cs.send_confirmation(s, irs, business_date=desk.today)
        desk.counterparty_answers(s, conf.trade_report_id)
        step(f"Re-validated and re-confirmed -> {t.status}; v1 confirmation SUPERSEDED")

    h("5. Things that go wrong")
    desk.go_to(date(2026, 7, 1))
    with session_scope(factory) as s:
        bad = ts.capture_trade(
            s,
            EquityTradeIn(
                side="BUY",
                symbol="HELIO",
                quantity=2_000,
                price=37.5,
                trade_date=desk.today,
                book_code="EQ-FLOW-PAR",
                counterparty_code="OLDFIELD",
                currency="EUR",
            ),
            business_date=desk.today,
        )
        _, result = ts.validate(s, bad.trade_ref, business_date=desk.today)
        for f in result.errors + result.warnings:
            step(f"{bad.trade_ref} {f.code}: {f.message}")
        ts.cancel(s, bad.trade_ref, "Wrong counterparty, rebooked", business_date=desk.today)
        step(f"{bad.trade_ref} cancelled")
    desk.go_to(date(2026, 7, 2))
    with session_scope(factory) as s:
        late = ts.capture_trade(
            s,
            EquityTradeIn(
                side="BUY",
                symbol="HELIO",
                quantity=1_500,
                price=33.25,
                trade_date=desk.today,
                book_code="EQ-FLOW-PAR",
                counterparty_code="BLUEPEAK",
                currency="EUR",
            ),
            business_date=desk.today,
        )
        ts.validate(s, late.trade_ref, business_date=desk.today)
        step(f"{late.trade_ref} validated but its confirmation is never sent (will break at settlement)")

    h("6. Partial sale of AURA, coupons and fixings")
    desk.go_to(date(2026, 9, 15))
    sell = desk.book_and_confirm(
        EquityTradeIn(
            side="SELL",
            symbol="AURA",
            quantity=4_000,
            price=51.65,
            trade_date=desk.today,
            book_code="EQ-FLOW-PAR",
            counterparty_code="ATLAS_AM",
            currency="EUR",
        )
    )
    desk.go_to(TARGET.add_business_days(AS_OF, 1))
    with session_scope(factory) as s:
        md.upsert_fixing(s, FixingIn(index_name="EURIBOR-6M", fixing_date=MISSING_FIXING_DATE, value=0.02215))
        rerun = lc.run_eod(s, AS_OF)
        desk.eod_reports.append(rerun)
        step(
            f"Ops loads the missing fixing late, re-runs EOD {AS_OF}: {rerun.fixings_applied} fixing applied"
        )
        for e in lc.list_exceptions(s):
            if e.category == "MISSING_FIXING":
                lc.resolve_exception(s, e.id, "Fixing loaded late from the administrator's publication")
        again = lc.run_eod(s, AS_OF)
        step(f"Idempotency check: {again.fixings_applied} fixings, {again.payments_processed} payments")
    reports = desk.eod_reports
    step(
        f"{len(reports)} EOD batch runs: {sum(r.fixings_applied for r in reports)} fixings, "
        f"{sum(r.payments_processed for r in reports)} payments, "
        f"{sum(len(r.settled) for r in reports)} settlements"
    )

    h(f"7. Audit trail of the swap {irs}")
    with session_scope(factory) as s:
        for e in ts.get_trade(s, irs).events:
            move = (
                f"{e.from_status or '':>9} -> {e.to_status:<9}" if e.from_status != e.to_status else " " * 22
            )
            p = e.payload
            extra = (
                p.get("reason")
                or (f"rate {p['rate']:.4%}" if "rate" in p else "")
                or (f"{p['type']} {p['amount']:,.2f}" if "amount" in p else p.get("trade_report_id", ""))
            )
            print(f"    {e.business_date}  v{e.version}  {e.event_type:<20}{move}  {extra}")

    h(f"8. Positions and P&L as of {AS_OF}")
    with session_scope(factory) as s:
        report = pnl.pnl_report(s, AS_OF)
        print(
            f"    {'Book':<14}{'Instrument':<16}{'Qty':>13}{'Mkt px':>10}{'MV':>14}"
            f"{'Realized':>12}{'Unreal.':>12}{'Carry':>11}{'Total':>12}{'DV01':>9}"
        )
        for p in report.positions:
            px = f"{p.market_price:.3%}" if p.product_type == "IRS" else f"{p.market_price:.4f}"
            dv01 = f"{p.dv01:,.0f}" if p.dv01 is not None else ""
            print(
                f"    {p.book:<14}{p.instrument:<16}{p.quantity:>13,.0f}{px:>10}{p.market_value:>14,.0f}"
                f"{p.realized_pnl:>12,.0f}{p.unrealized_pnl:>12,.0f}{p.carry_pnl:>11,.0f}{p.total_pnl:>12,.0f}"
                f"{dv01:>9}"
            )
        print(
            f"\n    Total P&L: {report.total_pnl}   Daily P&L vs {report.previous_date}: {report.daily_pnl}"
        )
        open_exc = lc.list_exceptions(s)
        print(f"    Open exceptions: {len(open_exc)}")
        for e in open_exc:
            print(f"      - [{e.category}] {e.message}")
    _ = (buy, sell)
    print()


if __name__ == "__main__":  # pragma: no cover
    run()
