# TradeFlow — a mini front-to-back trade lifecycle system

[![CI](https://github.com/rayangarch/tradeflow/actions/workflows/ci.yml/badge.svg)](https://github.com/rayangarch/tradeflow/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Tests](https://img.shields.io/badge/tests-132%20passed-brightgreen)
![Coverage](https://img.shields.io/badge/coverage-97%25-brightgreen)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

TradeFlow follows a trade **from the moment a trader books it to the moment it stops existing**:
capture, pre-trade validation, FIX confirmation with the counterparty, settlement, index fixings,
coupon payments, maturity, and the positions and P&L it produces along the way. Everything is
exposed through a REST API and stored in a relational database, with a full audit trail.

It covers three products that behave very differently over their life:

| Product | What makes it interesting |
|---|---|
| **Cash equity** | Simple economics, but positions, average cost and realized / unrealized P&L |
| **Fixed-rate bond** | Accrued interest at settlement, coupon schedule (ACT/ACT-ICMA, end-of-month rule), redemption |
| **Interest rate swap** | Two legs, floating rate fixings, schedule generation, mark-to-market and DV01 from a zero curve |

> I built this project to have, in code, the end-to-end picture that a Business Analyst or Product
> Manager in capital markets works with every day: who touches a trade, in what order, what can go
> wrong, and what the business rules are. The [`docs/`](docs/) folder is written the way I would
> write specifications for a development team.

---

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [The demo scenario](#the-demo-scenario)
- [Architecture](#architecture)
- [Trade lifecycle](#trade-lifecycle)
- [API overview](#api-overview)
- [Project structure](#project-structure)
- [Design choices and simplifications](#design-choices-and-simplifications)
- [Documentation](#documentation)

## What it does

- **Trade capture** for equities, bonds and swaps, with defaults a desk would expect (T+2 settlement on the
  TARGET calendar, swap start at spot, accrued interest computed at settlement).
- **Pre-trade validation**: 22 rules with stable codes (`VAL-001` … `VAL-065`). Blocking *errors*
  (inactive counterparty, holiday settlement date, book limit, matured bond…) are kept separate from
  *warnings* (fat-finger price vs last close, off-market swap rate vs par).
- **State machine**: `PENDING → VALIDATED → CONFIRMED → SETTLED → MATURED`, plus `CANCELLED`. Every
  transition is checked; an illegal action is refused with a `409 Conflict`.
- **Amendments with versioning**: every change creates a new immutable version, a field-level diff in
  the event log, regenerated cashflows, and sends the trade back through validation and confirmation.
- **FIX 4.4 confirmations**: a small dependency-free FIX engine (BodyLength, CheckSum, parsing).
  `TradeCaptureReport (35=AE)` New / Replace / Cancel out, `TradeCaptureReportAck (35=AR)` in,
  **automatic matching** of quantity, price and settlement date, and disputes when they differ.
- **End-of-day batch**: applies fixings, settles confirmed trades, pays coupons, matures trades. It is
  **idempotent** (safe to re-run) and raises **operational exceptions** (missing fixing, unconfirmed trade
  at settlement, confirmation break) that operations can resolve with a comment.
- **Positions and P&L**: trade-date positions, average-cost realized / unrealized P&L, bond carry,
  swap MTM and DV01, daily P&L vs the previous business day.
- **Audit trail**: append-only event log with acting user (`X-User` header), from/to status and payload.

## Quick start

Requires Python 3.11+.

```bash
git clone https://github.com/rayangarch/tradeflow.git
cd tradeflow
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

tradeflow demo            # six months of trading, printed as a story (in-memory DB)
tradeflow serve --seed    # REST API on http://127.0.0.1:8000/docs with sample data
pytest                    # 132 tests
```

With Docker:

```bash
docker build -t tradeflow .
docker run -p 8000:8000 tradeflow      # then open http://localhost:8000/docs
```

## The demo scenario

`tradeflow demo` replays June to December 2026 day by day on fictional reference data, running the
end-of-day batch every evening. An excerpt of the output:

```text
  3. Bond trade with a confirmation break
  > TF-000002 captured, accrued interest at settlement 0.76639 pts
  > FIX out: 8=FIX.4.4|9=347|35=AE|49=TRADEFLOW|56=CPTYGW|34=2|...|571=TF-000002-V1|487=0|856=0|...
  > Counterparty booked 101.50 -> confirmation DISPUTED (price: ours=101.55 theirs=101.5)
  > [EOD 2026-06-03] TF-000001 settled
  > Exception #1 [CONFIRMATION_MISMATCH] TF-000002-V1: price: ours=101.55 theirs=101.5
  > Re-sent as TF-000002-V1-R2 (Replace, 487=2), affirmed -> CONFIRMED

  5. Things that go wrong
  > TF-000004 VAL-003: Counterparty is inactive (KYC / onboarding not complete)
  > TF-000004 VAL-050: Price 37.5 deviates 12.0% from last market price 33.4724 (tolerance 10%)
  > TF-000004 cancelled
  > TF-000005 validated but its confirmation is never sent (will break at settlement)

  6. Partial sale of AURA, coupons and fixings
  > [EOD 2026-07-06] EXCEPTION TF-000005 reached settlement date 2026-07-06 while VALIDATED
  > [EOD 2026-09-30] 1 payment(s) processed
  > [EOD 2026-12-07] EXCEPTION No EURIBOR-6M fixing for 2026-12-07 (cashflow 24)
  > [EOD 2026-12-09] 1 payment(s) processed
  > Ops loads the missing fixing late, re-runs EOD 2026-12-18: 1 fixing applied
  > Idempotency check: 0 fixings, 0 payments

  7. Audit trail of the swap TF-000003
    2026-06-05  v1  NEW                           -> PENDING
    2026-06-05  v1  VALIDATE              PENDING -> VALIDATED
    2026-06-05  v1  CONFIRMATION_SENT                           TF-000003-V1
    2026-06-05  v1  CONFIRM             VALIDATED -> CONFIRMED  TF-000003-V1
    2026-06-05  v1  FIXING                                      rate 2.3420%
    2026-06-08  v2  AMEND               CONFIRMED -> PENDING    Client increased size by phone
    2026-06-08  v2  VALIDATE              PENDING -> VALIDATED
    2026-06-08  v2  CONFIRMATION_SENT                           TF-000003-V2
    2026-06-08  v2  CONFIRM             VALIDATED -> CONFIRMED  TF-000003-V2
    2026-06-08  v2  FIXING                                      rate 2.3420%
    2026-06-09  v2  SETTLE              CONFIRMED -> SETTLED
    2026-12-09  v2  COUPON                                      FLOAT 357,155.00
    2026-12-18  v2  FIXING                                      rate 2.2150%

  8. Positions and P&L as of 2026-12-18
    Book          Instrument                Qty    Mkt px            MV    Realized     Unreal.      Carry       Total     DV01
    EQ-FLOW-PAR   AURA                    6,000   63.9248       383,549     -19,800      43,949          0      24,149
    EQ-FLOW-PAR   HELIO                   1,500   26.6354        39,953           0      -9,922          0      -9,922
    FI-CREDIT-PAR VRDN-4.25-2028      5,000,000  100.9331     5,092,775           0     -30,845    114,050      83,205
    RATES-EUR-PAR TF-000003          30,000,000    2.900%      -874,858     357,155    -874,858          0    -517,703   12,987

    Total P&L: {'EUR': -420271.25}   Daily P&L vs 2026-12-17: {'EUR': 6595.35}
```

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        UI[Swagger UI / curl / scripts]
        CPTY[Counterparty FIX gateway<br/>or built-in simulator]
    end
    subgraph API[REST API — FastAPI]
        R1[Trades] --- R2[Confirmations] --- R3[Market data] --- R4[Operations & reporting]
    end
    subgraph Services[Application services — one transaction per call]
        TS[Trade service] --> EV[Event recorder<br/>+ state machine]
        CS[Confirmation service] --> EV
        LC[EOD lifecycle batch] --> EV
        PNL[Positions & P&L]
    end
    subgraph Domain[Pure domain logic — no I/O]
        CAL[Calendars & day counts] --> SCH[Schedules]
        SCH --> PRD[Products & cashflows]
        CRV[Zero curve] --> PRC[Pricing]
        VAL[Validation rules]
        SM[State machine]
        FIX[FIX 4.4 engine]
    end
    DB[(SQLite / any SQLAlchemy DB)]
    UI --> API
    CPTY <--> R2
    API --> Services
    Services --> Domain
    Services --> DB
```

The **domain layer has no database and no HTTP**: day counts, schedules, pricing, validation rules,
the state machine and the FIX engine are pure functions, which is why they are easy to test.
See [docs/architecture.md](docs/architecture.md).

## Trade lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDING: NEW (capture)
    PENDING --> VALIDATED: VALIDATE
    PENDING --> PENDING: VALIDATION_FAILED
    VALIDATED --> CONFIRMED: CONFIRM (FIX ack matched or manual)
    VALIDATED --> VALIDATED: CONFIRMATION_SENT / REJECTED
    CONFIRMED --> SETTLED: SETTLE (EOD, on settlement / effective date)
    SETTLED --> SETTLED: FIXING / COUPON (EOD)
    SETTLED --> MATURED: MATURITY (EOD, all cashflows paid)
    PENDING --> PENDING: AMEND
    VALIDATED --> PENDING: AMEND
    CONFIRMED --> PENDING: AMEND
    PENDING --> CANCELLED: CANCEL
    VALIDATED --> CANCELLED: CANCEL
    CONFIRMED --> CANCELLED: CANCEL
    MATURED --> [*]
    CANCELLED --> [*]
```

Details, event catalogue and exception playbook: [docs/trade_lifecycle.md](docs/trade_lifecycle.md).

## API overview

Interactive documentation is generated at `/docs` (Swagger) and `/redoc`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/trades` | Capture an equity, bond or swap trade |
| `GET` | `/trades?status=&product_type=&book=` | Search trades |
| `GET` | `/trades/{ref}` · `/events` · `/versions` · `/cashflows` | Trade, audit trail, versions, schedule |
| `POST` | `/trades/{ref}/validate` | Run validation rules (`422` with findings if blocked) |
| `POST` | `/trades/{ref}/amend` · `/cancel` | Amend (new version) or cancel |
| `POST` | `/trades/{ref}/confirmations` | Send FIX `TradeCaptureReport` |
| `POST` | `/confirmations/inbound` | Receive a raw FIX `TradeCaptureReportAck` |
| `POST` | `/simulator/counterparty-ack` | Play the counterparty (accept, reject, or book a different price) |
| `POST` | `/trades/{ref}/confirm-manually` | Phone / paper affirmation, comment mandatory |
| `POST` | `/market-data/prices` · `/fixings` · `/curves` | Load market data |
| `POST` | `/eod/run?as_of=` · `/eod/run-range` | End-of-day batch |
| `GET` | `/exceptions` · `POST /exceptions/{id}/resolve` | Operational breaks |
| `GET` | `/positions?as_of=` · `/pnl?as_of=&book=` | Positions, total and daily P&L |

A complete walkthrough with `curl` is in [examples/api_walkthrough.sh](examples/api_walkthrough.sh).

```bash
curl -s -X POST localhost:8000/trades -H 'Content-Type: application/json' -H 'X-User: alice' -d '{
  "product_type": "IRS", "side": "PAY_FIXED", "quantity": 25000000,
  "trade_date": "2026-06-05", "book_code": "RATES-EUR-PAR", "counterparty_code": "BLUEPEAK",
  "currency": "EUR", "irs": {"maturity_date": "2031-06-09", "fixed_rate": 0.029}
}'
```

## Project structure

```text
src/tradeflow/
├── domain/          pure business logic: enums, calendars, day counts, schedules, products,
│                    zero curve, pricing, validation rules, state machine
├── fix/             FIX 4.4 encoder/decoder and trade confirmation messages
├── db/              SQLAlchemy models and session handling
├── services/        trade, confirmation, lifecycle (EOD), market data, positions & P&L
├── api/             FastAPI app and routers
├── schemas.py       request / response models (Pydantic)
├── seed.py          fictional reference data and deterministic market data
├── demo.py          the end-to-end scenario
└── cli.py           `tradeflow demo | serve | init-db | eod`
tests/               132 tests: unit (domain, FIX), service, end-to-end API, CLI
docs/                business and functional documentation
```

## Design choices and simplifications

Choices a reviewer is likely to ask about:

- **Event log + current state.** Trades keep their current state in one row (fast reads) and every change
  is appended to `trade_events` and `trade_versions` (audit). This is lighter than full event sourcing
  but still answers "who changed what, when, and why".
- **Amend = back to PENDING.** Any economic change invalidates the previous validation and confirmation.
  The old FIX confirmation is marked `SUPERSEDED` and the new one is sent as a `Replace (487=2)`.
- **Trade-date, economic P&L.** P&L does not wait for settlement or confirmation; operational status
  never changes the economics. The identity `Total P&L = market value + cash exchanged` is tested.
- **Single-curve framework.** One zero curve per currency both discounts and projects floating rates.
  Good enough to show how a swap is valued; a production system would use OIS discounting.
- **Out of scope for v1** (see [docs/roadmap.md](docs/roadmap.md)): post-settlement amendments,
  partial terminations, FX and multi-currency P&L, fees and commissions, ex-coupon periods,
  settlement instructions (SSI), authentication and four-eyes approval.

## Documentation

| Document | For whom | Content |
|---|---|---|
| [Business requirements](docs/business_requirements.md) | Business, product | Scope, actors, functional requirements, business rules, NFRs |
| [User stories](docs/user_stories.md) | Product, developers, QA | Epics and stories with Gherkin acceptance criteria, traceability to tests |
| [Trade lifecycle](docs/trade_lifecycle.md) | Operations, BA | State machine, event catalogue, EOD batch, exception playbook |
| [FIX confirmations](docs/fix_confirmations.md) | Integration, ops | Message flow, field mapping per product, matching rules, examples |
| [P&L methodology](docs/pnl_methodology.md) | Product control, risk | Sign convention, average cost, carry, swap MTM, worked examples |
| [Data model](docs/data_model.md) | Developers | Entity-relationship diagram and table dictionary |
| [Architecture](docs/architecture.md) | Developers | Layers and design decisions |
| [Roadmap](docs/roadmap.md) | Product | Prioritised backlog for the next versions |

---

*Personal project. All counterparties, instruments, prices and fixings are fictional and generated
deterministically. Not affiliated with any financial institution.*
