# Business Requirements Document — TradeFlow v1.0

| | |
|---|---|
| **Document owner** | Rayan Garch (Business Analyst / Product) |
| **Status** | Approved for v1.0 |
| **Related documents** | [User stories](user_stories.md) · [Trade lifecycle](trade_lifecycle.md) · [FIX confirmations](fix_confirmations.md) · [P&L methodology](pnl_methodology.md) |

## 1. Context and problem statement

A small trading floor trades cash equities, fixed-rate bonds and EUR interest rate swaps. Today, the
information about a trade lives in several places: the trader's blotter, e-mails with the
counterparty, a spreadsheet of fixings and a separate P&L file. This causes four recurring problems:

1. **No single source of truth.** Nobody can say with certainty which version of a trade is the right one
   after it was changed by phone.
2. **Late detection of breaks.** Confirmation mismatches and unconfirmed trades are found on settlement day,
   when it is expensive to fix them.
3. **Manual lifecycle processing.** Fixings and coupons are applied by hand, so they are sometimes missed
   or applied twice.
4. **P&L that cannot be explained.** P&L is a number without a breakdown, so product control cannot tell
   a market move from a booking error.

## 2. Objectives

| # | Objective | Measure of success |
|---|---|---|
| O1 | One golden record per trade, with every version and every change kept | 100% of changes visible in the audit trail with user, time and reason |
| O2 | Detect errors before the trade leaves the front office | Blocking validation rules run before any confirmation can be sent |
| O3 | Electronic confirmation with automatic matching | Mismatches raised as exceptions the same day |
| O4 | Automated, repeatable lifecycle processing | EOD batch can be re-run with no side effect (idempotent) |
| O5 | Explainable P&L | P&L split into realized, unrealized and carry, with a daily figure |

## 3. Scope

### In scope (v1.0)

- Products: cash equities, fixed-rate bullet bonds, vanilla fixed/float interest rate swaps (single currency).
- Trade capture, validation, amendment, cancellation, versioning and audit trail.
- FIX 4.4 trade confirmation (send, acknowledge, match, dispute) and manual confirmation.
- End-of-day processing: fixings, settlement, coupon and swap payments, maturity.
- Operational exception management.
- Reference data (counterparties, books, instruments) and market data (prices, fixings, curves).
- Trade-date positions, P&L breakdown, daily P&L, swap DV01.
- REST API for every function.

### Out of scope (v1.0) — see [roadmap](roadmap.md)

- Order management and execution (TradeFlow starts once the trade is done).
- Post-settlement amendments, partial terminations, novations.
- FX trades and multi-currency P&L translation.
- Fees, commissions, taxes; ex-coupon periods; corporate actions and dividends.
- Settlement instructions (SSI), payment messages (SWIFT MT/ISO 20022), nostro reconciliation.
- User authentication, entitlements and four-eyes approval.
- Regulatory reporting (EMIR, MiFIR).

## 4. Actors

| Actor | Role in the process | Main interactions |
|---|---|---|
| **Trader** | Books and amends trades | Capture, amend, cancel |
| **Middle office** | Checks trades before they go out | Validation, confirmation, manual affirmation |
| **Counterparty** | Confirms its own version of the trade | FIX acknowledgement (accept / reject / different economics) |
| **Operations** | Runs the end-of-day, handles breaks | EOD batch, exceptions, late market data |
| **Product control** | Explains the P&L | Positions, P&L reports |
| **Market data team** | Provides prices, fixings and curves | Market data uploads |

## 5. Functional requirements

Priority uses MoSCoW: **M**ust, **S**hould, **C**ould.

### 5.1 Reference and market data

| ID | Requirement | Priority |
|---|---|---|
| FR-01 | The system shall store counterparties with a unique code, a name, an LEI and an active flag. | M |
| FR-02 | The system shall store books with a desk, a base currency and a maximum quantity / notional per trade. | M |
| FR-03 | The system shall store listed instruments (equities and bonds). A bond shall not be created without coupon rate, issue date and maturity date. | M |
| FR-04 | The system shall accept closing prices, index fixings and zero curves, and shall replace an existing value for the same key (upsert). | M |
| FR-05 | The system shall reject an index fixing outside [-5%, 30%], to catch values entered in percent instead of decimals. | S |

### 5.2 Trade capture

| ID | Requirement | Priority |
|---|---|---|
| FR-10 | A user shall be able to capture an equity, bond or swap trade through the API. | M |
| FR-11 | Each trade shall receive a unique reference `TF-nnnnnn` and start in status `PENDING`, version 1. | M |
| FR-12 | If no settlement date is given, it shall default to trade date + 2 business days on the calendar of the trade currency (TARGET for EUR). | M |
| FR-13 | For a swap, the start date shall default to the settlement date (spot start). | M |
| FR-14 | For a bond, the accrued interest at settlement shall be computed and stored on the trade. | M |
| FR-15 | The cashflow schedule (bond coupons and redemption, swap fixed and floating legs) shall be generated at capture. | M |

### 5.3 Validation

| ID | Requirement | Priority |
|---|---|---|
| FR-20 | Validation shall run the rules listed in §6 and return blocking **errors** and non-blocking **warnings**, each with a stable code. | M |
| FR-21 | A trade with at least one error shall stay `PENDING`; the failed attempt shall be recorded in the audit trail. | M |
| FR-22 | A trade without errors shall move to `VALIDATED`; warnings shall be recorded with the event. | M |
| FR-23 | Only a `VALIDATED` trade can be sent for confirmation. | M |

### 5.4 Amendment and cancellation

| ID | Requirement | Priority |
|---|---|---|
| FR-30 | A trade can be amended while `PENDING`, `VALIDATED` or `CONFIRMED`. A reason is mandatory. | M |
| FR-31 | An amendment shall create a new version with a full snapshot, record a field-level diff, regenerate the cashflows and send the trade back to `PENDING`. | M |
| FR-32 | An amendment that changes nothing shall be rejected. | S |
| FR-33 | Any confirmation sent for a previous version shall be marked `SUPERSEDED`. The next confirmation shall be a FIX *Replace*. | M |
| FR-34 | A trade can be cancelled while `PENDING`, `VALIDATED` or `CONFIRMED`. A reason is mandatory. Its future cashflows shall be cancelled. | M |
| FR-35 | If a confirmation was already sent, cancelling the trade shall send a FIX *Cancel* to the counterparty. | M |
| FR-36 | The instrument of a trade cannot be amended (cancel and rebook instead). | S |

### 5.5 Confirmation

| ID | Requirement | Priority |
|---|---|---|
| FR-40 | The system shall send a FIX 4.4 `TradeCaptureReport` (35=AE) containing the economics of the current version. | M |
| FR-41 | The system shall accept a FIX `TradeCaptureReportAck` (35=AR), check its BodyLength and CheckSum, and link it to the original report. | M |
| FR-42 | If the counterparty accepts and its quantity, price and settlement date match ours, the trade shall move to `CONFIRMED`. | M |
| FR-43 | If they do not match, the confirmation shall be `DISPUTED` and a `CONFIRMATION_MISMATCH` exception raised with the differences. | M |
| FR-44 | If the counterparty rejects, the confirmation shall be `REJECTED` and a `CONFIRMATION_REJECTED` exception raised. | M |
| FR-45 | An acknowledgement for a superseded confirmation shall be refused. | M |
| FR-46 | Middle office can confirm a trade manually (phone, paper), with a mandatory comment. | S |
| FR-47 | Only one confirmation per trade version can be awaiting an answer at a time. | S |

### 5.6 Lifecycle processing (end of day)

| ID | Requirement | Priority |
|---|---|---|
| FR-50 | For each floating cashflow whose fixing date is reached, the EOD shall apply the fixing and compute the amount. | M |
| FR-51 | If the fixing is missing, a `MISSING_FIXING` exception shall be raised and the cashflow left unfixed; it shall be fixed by a later EOD once the fixing is loaded. | M |
| FR-52 | A `CONFIRMED` trade whose settlement date is reached shall move to `SETTLED`, and the settlement cash movement shall be recorded. | M |
| FR-53 | A trade not `CONFIRMED` on its settlement date shall raise an `UNCONFIRMED_AT_SETTLEMENT` exception. | M |
| FR-54 | Fixed cashflows of settled trades whose payment date is reached shall be paid and recorded as cash movements. | M |
| FR-55 | A settled bond or swap whose cashflows are all paid and whose maturity date is reached shall move to `MATURED`. | M |
| FR-56 | Running the EOD again for the same date shall have no effect, and shall not duplicate exceptions. | M |
| FR-57 | The EOD can be run for a range of dates (catch-up). | S |

### 5.7 Exceptions

| ID | Requirement | Priority |
|---|---|---|
| FR-60 | Exceptions shall have a category, a message, a business date and a link to the trade. | M |
| FR-61 | Operations can resolve an exception with a mandatory comment; open and resolved exceptions can be listed. | M |

### 5.8 Positions and P&L

| ID | Requirement | Priority |
|---|---|---|
| FR-70 | Positions shall be computed on trade date, by book and instrument (each swap is its own position). Cancelled trades are excluded. | M |
| FR-71 | Equity and bond P&L shall be split into realized and unrealized using the average cost method; bond P&L shall also show carry. | M |
| FR-72 | Swaps shall be valued by discounting their cashflows on the zero curve; DV01 shall be shown. | M |
| FR-73 | The report shall show total P&L and daily P&L (vs previous business day) by currency. | M |
| FR-74 | When market data is missing, the position shall still be shown, with a warning explaining the fallback used. | S |

### 5.9 Audit

| ID | Requirement | Priority |
|---|---|---|
| FR-80 | Every event shall record the trade version, business date, previous and new status, payload and acting user. | M |
| FR-81 | Events and versions are append-only: they are never updated or deleted. | M |

## 6. Business rules — validation catalogue

| Code | Rule | Type |
|---|---|---|
| VAL-001 | Book must exist | Error |
| VAL-002 | Counterparty must exist | Error |
| VAL-003 | Counterparty must be active (KYC / onboarding complete) | Error |
| VAL-010 | Side must match the product (BUY/SELL for equity and bond, PAY_FIXED/RECEIVE_FIXED for swaps) | Error |
| VAL-020 | Settlement date cannot be before trade date | Error |
| VAL-021 | Trade date must be a business day of the currency calendar | Error |
| VAL-022 | Settlement date must be a business day of the currency calendar | Error |
| VAL-030 | Quantity / notional must be strictly positive | Error |
| VAL-031 | Quantity / notional cannot exceed the book limit | Error |
| VAL-032 | Price must be strictly positive (equity, bond) | Error |
| VAL-040 | Instrument must exist (equity, bond) | Error |
| VAL-041 | Instrument type must match the product | Error |
| VAL-042 | Instrument must be active | Error |
| VAL-043 | Trade currency must equal instrument currency | Error |
| VAL-044 | Bond must not mature on or before settlement | Error |
| VAL-050 | Price more than 10% away from the last close ("fat finger") | Warning |
| VAL-060 | Swap terms must be present | Error |
| VAL-061 | Swap maturity must be after start date | Error |
| VAL-062 | Swap cannot start before trade date | Error |
| VAL-063 | Fixed rate must be within [-5%, 25%] | Error |
| VAL-064 | Swap currency must equal trade currency | Error |
| VAL-065 | Fixed rate more than 50bp away from the market par rate (off-market swap) | Warning |

The fat-finger tolerance is configurable (`TRADEFLOW_FAT_FINGER_TOLERANCE`).

## 7. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-01 | **Auditability**: every change traceable to a user, a time and a reason (`X-User` header). |
| NFR-02 | **Consistency**: one database transaction per API call — a failed call leaves no partial change. |
| NFR-03 | **Idempotency**: the EOD batch can be re-run safely. |
| NFR-04 | **Determinism**: same inputs give the same schedules, prices and P&L (no hidden clock in the domain logic). |
| NFR-05 | **Testability**: business logic isolated from I/O; automated tests run on every commit (CI). |
| NFR-06 | **Portability**: SQLite by default; any SQLAlchemy-supported database through `TRADEFLOW_DATABASE_URL`. |
| NFR-07 | **Self-documenting API**: OpenAPI specification generated from the code. |

## 8. Assumptions and simplifications

- One calendar per currency: TARGET for EUR, weekends only for others.
- Bonds: bullet, fixed coupon, no ex-coupon period, no amortisation; accrual on unadjusted dates.
- Swaps: single-curve valuation (the same curve discounts and projects), no payment lag, no compounding.
- All P&L in trade currency; no FX conversion.
- Settlement is assumed successful once the trade is confirmed and the date is reached (no failed settlements).

## 9. Glossary

| Term | Meaning |
|---|---|
| **Accrued interest** | Part of the next coupon earned by the seller, paid by the buyer at settlement. |
| **Affirmation** | The counterparty agreeing that our version of the trade is correct. |
| **Book** | Accounting unit grouping the trades of a desk or strategy. |
| **Carry** | P&L from the passage of time: coupons and accrued interest. |
| **Clean / dirty price** | Bond price without / with accrued interest. |
| **DV01** | Change in value for a 1 basis point parallel rise in rates. |
| **EOD** | End of day: the batch that processes lifecycle events after the market closes. |
| **Fixing** | Published value of a floating index (e.g. EURIBOR-6M) on a given date. |
| **LEI** | Legal Entity Identifier, the 20-character global identifier of a legal entity. |
| **Par rate** | Fixed rate that gives a swap a value of zero today. |
| **TARGET** | The Eurosystem payment calendar used for EUR business days. |
