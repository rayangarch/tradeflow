# Data model

Models: [`db/models.py`](../src/tradeflow/db/models.py). Tables are created with
`tradeflow init-db` (SQLite by default, any SQLAlchemy database through `TRADEFLOW_DATABASE_URL`).

```mermaid
erDiagram
    COUNTERPARTIES ||--o{ TRADES : "is the other side of"
    BOOKS ||--o{ TRADES : contains
    INSTRUMENTS |o--o{ TRADES : "is traded in (equity, bond)"
    TRADES ||--|{ TRADE_VERSIONS : "has"
    TRADES ||--|{ TRADE_EVENTS : "has"
    TRADES ||--o{ CASHFLOWS : "generates"
    TRADES ||--o{ CONFIRMATIONS : "is confirmed by"
    TRADES ||--o{ CASH_MOVEMENTS : "moves cash"
    CASHFLOWS |o--o{ CASH_MOVEMENTS : "is paid by"
    TRADES |o--o{ EXCEPTIONS : "raises"
    INSTRUMENTS ||--o{ MARKET_PRICES : "has"

    TRADES {
        int id PK
        string trade_ref UK "TF-000001"
        string product_type "EQUITY | BOND | IRS"
        string status
        int version
        string side
        date trade_date
        date settlement_date
        float quantity "shares, face or notional"
        float price "price, clean % or null"
        float accrued_interest "bond, % of par"
        json economics "IRS terms"
    }
    TRADE_VERSIONS {
        int trade_id FK
        int version
        json snapshot
        string reason
        string created_by
    }
    TRADE_EVENTS {
        int trade_id FK
        int version
        string event_type
        date business_date
        string from_status
        string to_status
        json payload
        string created_by
    }
    CASHFLOWS {
        int trade_id FK
        int trade_version
        string cf_type "COUPON | PRINCIPAL | FIXED | FLOAT"
        string status "PROJECTED | FIXED | PAID | CANCELLED"
        date fixing_date
        date payment_date
        float notional "signed"
        float rate
        float amount "signed"
    }
    CONFIRMATIONS {
        int trade_id FK
        int trade_version
        string direction "OUTBOUND | INBOUND"
        string msg_type "AE | AR"
        string trade_report_id
        string status
        text raw_message
    }
    FIXINGS {
        string index_name
        date fixing_date
        float value
    }
    CURVES {
        string currency
        date curve_date
        json points "tenor years -> zero rate"
    }
```

## Table dictionary

| Table | Purpose | Key rules |
|---|---|---|
| `counterparties` | Legal entities we trade with | `code` unique; `active=false` blocks validation (VAL-003) |
| `books` | Accounting units | `code` unique; `max_notional` per trade (VAL-031) |
| `instruments` | Listed equities and bonds | `symbol`, `isin` unique; bond static data mandatory for bonds |
| `trades` | **Current** state of each trade | One row per trade, updated in place; `version` incremented on amend |
| `trade_versions` | Immutable snapshot of each version | Unique (`trade_id`, `version`); append-only |
| `trade_events` | Append-only lifecycle log | Never updated or deleted |
| `cashflows` | Schedules generated from the trade | Old versions kept as `CANCELLED`, never deleted |
| `confirmations` | Every FIX message in and out, raw | Linked by `trade_report_id` |
| `cash_movements` | Cash ledger written by the EOD | Settlement, coupons, principal, swap payments |
| `exceptions` | Operational breaks | De-duplicated while open; resolution comment mandatory |
| `market_prices` | Closing prices | Unique (`instrument_id`, `price_date`) |
| `fixings` | Index fixings | Unique (`index_name`, `fixing_date`) |
| `curves` | Zero curves | Unique (`currency`, `curve_date`) |

## Why "current state + event log"?

A pure event-sourced design would rebuild every trade from its events. It is elegant but makes simple
queries ("all confirmed swaps in this book") expensive and harder to explain to a business audience.
TradeFlow keeps the **current state** in `trades` for reads and the **history** in `trade_versions`
and `trade_events` for audit. Both are written in the same database transaction, so they cannot diverge.
