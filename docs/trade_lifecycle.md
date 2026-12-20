# Trade lifecycle

## 1. Statuses

| Status | Meaning | Who moves the trade here |
|---|---|---|
| `PENDING` | Captured or amended; not yet checked | Trader (capture, amend) |
| `VALIDATED` | Passed every blocking rule; can be sent to the counterparty | Middle office (validate) |
| `CONFIRMED` | The counterparty agrees with our version | FIX acknowledgement matched, or manual affirmation |
| `SETTLED` | Settlement (cash products) or effective date (swaps) reached | EOD batch |
| `MATURED` | All cashflows paid and maturity reached (bonds, swaps) | EOD batch |
| `CANCELLED` | Removed from positions and processing | Trader (cancel) |

`MATURED` and `CANCELLED` are terminal: nothing can happen to the trade afterwards.

## 2. State machine

```mermaid
stateDiagram-v2
    [*] --> PENDING: NEW
    PENDING --> VALIDATED: VALIDATE
    PENDING --> PENDING: VALIDATION_FAILED / AMEND
    VALIDATED --> CONFIRMED: CONFIRM
    VALIDATED --> PENDING: AMEND
    CONFIRMED --> SETTLED: SETTLE
    CONFIRMED --> PENDING: AMEND
    SETTLED --> MATURED: MATURITY
    PENDING --> CANCELLED: CANCEL
    VALIDATED --> CANCELLED: CANCEL
    CONFIRMED --> CANCELLED: CANCEL
```

The full transition table lives in [`domain/state_machine.py`](../src/tradeflow/domain/state_machine.py).
Every event goes through it — including events that do not change the status (fixings, coupons,
confirmation messages) — so that, for example, no fixing can ever be applied to a cancelled trade.
A refused transition returns **409 Conflict** with the reason.

## 3. Event catalogue

| Event | Status change | Triggered by | Payload |
|---|---|---|---|
| `NEW` | → PENDING | `POST /trades` | Full snapshot |
| `VALIDATE` | PENDING → VALIDATED | `POST /trades/{ref}/validate` | Findings (warnings) |
| `VALIDATION_FAILED` | none | same | Findings (errors, warnings) |
| `CONFIRMATION_SENT` | none | `POST /trades/{ref}/confirmations` | TradeReportID, NEW or REPLACE |
| `CONFIRM` | VALIDATED → CONFIRMED | Matched FIX ack, or `confirm-manually` | Method (FIX / MANUAL), report id or comment |
| `CONFIRMATION_REJECTED` | none | FIX ack rejected or mismatched | Reason, differences |
| `AMEND` | → PENDING, version + 1 | `POST /trades/{ref}/amend` | Reason, field-level diff (old / new) |
| `CANCEL` | → CANCELLED | `POST /trades/{ref}/cancel` | Reason |
| `SETTLE` | CONFIRMED → SETTLED | EOD | Settlement amount |
| `FIXING` | none | EOD | Index, fixing date, rate, amount |
| `COUPON` | none | EOD | Cashflow type, payment date, amount |
| `MATURITY` | SETTLED → MATURED | EOD | Maturity date |

Each event row also stores the trade **version**, the **business date**, the **from / to status**,
the **acting user** and a system timestamp.

## 4. Amendment policy

| Rule | Why |
|---|---|
| Allowed in `PENDING`, `VALIDATED`, `CONFIRMED` only | After settlement, cash has moved: a correction needs a different process (out of scope v1). |
| Reason mandatory | Audit and regulatory expectation. |
| New version + snapshot | The previous version stays readable forever (`GET /trades/{ref}/versions`). |
| Back to `PENDING` | The old validation and the counterparty's agreement were given on other economics. |
| Cashflows regenerated | Old unpaid cashflows are set to `CANCELLED`, new ones carry the new version number. |
| Previous confirmation `SUPERSEDED` | A late answer to the old version must not confirm the new one. |
| Instrument cannot change | Changing the instrument is a different trade: cancel and rebook. |

## 5. Cashflow statuses

```mermaid
stateDiagram-v2
    [*] --> PROJECTED: floating leg, rate unknown
    [*] --> FIXED: fixed leg, coupon, redemption
    PROJECTED --> FIXED: fixing applied (EOD)
    FIXED --> PAID: payment date reached and trade SETTLED (EOD)
    PROJECTED --> CANCELLED: trade amended or cancelled
    FIXED --> CANCELLED: trade amended or cancelled
```

## 6. End-of-day batch

`POST /eod/run?as_of=YYYY-MM-DD` (or `tradeflow eod --date`). Steps run in this order:

| Step | Selects | Action | Exception if… |
|---|---|---|---|
| 1. Fixings | `PROJECTED` floating cashflows of live trades with fixing date ≤ as-of | Look up the fixing, set rate and amount → `FIXED`, event `FIXING` | fixing missing → `MISSING_FIXING` |
| 2. Settlement | Trades with settlement date ≤ as-of, status `PENDING`/`VALIDATED`/`CONFIRMED` | `CONFIRMED` → `SETTLED`, settlement cash movement (equity, bond) | not confirmed → `UNCONFIRMED_AT_SETTLEMENT` |
| 3. Payments | `FIXED` cashflows of `SETTLED` trades with payment date ≤ as-of | → `PAID`, cash movement, event `COUPON` | — |
| 4. Maturity | `SETTLED` bonds and swaps with maturity ≤ as-of and no unpaid cashflow | → `MATURED` | — |

**Idempotency.** Every step selects on a status that the step itself changes, so a second run finds
nothing to do. Exceptions are de-duplicated: an identical open exception is not raised twice.

**Catch-up.** `POST /eod/run-range?start=&end=` runs every TARGET business day in the range, in order.

## 7. Exception playbook

| Category | Typical cause | Resolution |
|---|---|---|
| `MISSING_FIXING` | Index not published yet, or market data feed failure | Load the fixing (`POST /market-data/fixings`), re-run EOD, resolve with source |
| `UNCONFIRMED_AT_SETTLEMENT` | Confirmation never sent, or counterparty silent | Chase the counterparty; confirm (FIX or manual); the next EOD settles the trade |
| `CONFIRMATION_MISMATCH` | One side booked other economics | Agree who is right. If we are wrong: amend (sends a Replace). If they are: re-send after they fix their booking |
| `CONFIRMATION_REJECTED` | Counterparty does not recognise the trade | Check with the trader; cancel or correct and re-send |

Resolve with `POST /exceptions/{id}/resolve` and a comment explaining what was done.
