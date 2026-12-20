# Product roadmap

Prioritisation uses **RICE** (Reach × Impact × Confidence / Effort), scored from the point of view of
the users in the [business requirements](business_requirements.md#4-actors). Scores are relative; items are sorted by score.

## Next: v1.1 — make it safer to operate

| Item | Users | Why | R | I | C | E | RICE |
|---|---|---|---|---|---|---|---|
| Four-eyes approval for amendments above a threshold | Middle office, risk | Biggest operational risk today: one person can change a confirmed trade | 3 | 3 | 0.9 | 2 | 4.1 |
| Fees and commissions on trades | Product control | Closes the main gap between TradeFlow P&L and real P&L | 2 | 2 | 0.9 | 1 | 3.6 |
| Exception ageing and SLA dashboard | Operations | Breaks older than T+1 are the ones that cost money | 2 | 2 | 0.8 | 1 | 3.2 |
| Authentication and roles (trader, MO, ops) | All | Prerequisite for four-eyes; the `X-User` header is trusted today | 3 | 2 | 0.9 | 2 | 2.7 |

## v1.2 — more products and lifecycle events

| Item | Why |
|---|---|
| FX spot and forwards, multi-currency P&L translation | Most books are multi-currency |
| Post-settlement corrections (reversal + rebook) | Today, a settled trade cannot be corrected |
| Partial termination and novation of swaps | Frequent swap lifecycle events |
| Ex-coupon periods and dividends | More accurate bond and equity carry |

## v2 — market standards

| Item | Why |
|---|---|
| Dual-curve valuation (€STR discounting, EURIBOR projection) and curve bootstrapping from market quotes | Market standard since 2008 |
| FIX session layer (or QuickFIX), or FpML for OTC confirmations | Real counterparty connectivity |
| Settlement instructions (SSI) and payment messages (ISO 20022) | Back-office straight-through processing |
| Stored daily P&L and P&L attribution (market, carry, new trades, amendments) | Faster reports, explanation of daily moves |
| Event streaming (Kafka) for downstream systems (risk, accounting, regulatory reporting) | Decouple consumers from the database |

## Not planned

| Item | Reason |
|---|---|
| Order management / execution | A different product; TradeFlow starts once the trade is done |
| User interface | The API and Swagger are enough for the purpose of this project |
