# Architecture and design decisions

## Layers

```text
api/        HTTP only: routing, status codes, (de)serialisation. No business logic.
  │
services/   Use cases. Load data, call the domain, record events, write to the database.
  │         One call = one transaction (committed by the API dependency or by session_scope).
  │
domain/     Pure business logic. No database, no HTTP, no clock.
fix/        Pure protocol logic (encode / decode / build messages).
  │
db/         SQLAlchemy models and session handling.
```

The rule is that dependencies only point downwards. The domain can be tested with plain values, which is
why most of the 132 tests run in milliseconds.

## Decisions

### D1 — One state machine for every status change
**Decision.** All events, including those that keep the status, go through `next_status()` via
`services/events.record_event()`.
**Why.** Business rules about *what can happen when* live in one table that a business analyst can read,
not in `if` statements spread across services. It also guarantees that every change is logged.

### D2 — Current state + append-only history
See [data_model.md](data_model.md#why-current-state--event-log). Chosen over full event sourcing for
simpler queries with the same auditability.

### D3 — Validation rules as a registry of small functions
**Decision.** Each rule is a function registered with `@rule`, with a stable code.
**Why.** Adding a rule is one function and one test; codes give business users and support a shared
vocabulary ("the trade failed VAL-022").

### D4 — Errors vs warnings
**Decision.** Blocking errors and non-blocking warnings are separate lists.
**Why.** A fat-finger alert must not stop a genuine off-market trade, but it must be visible and recorded.

### D5 — Idempotent EOD
**Decision.** Each step selects records by the status it changes; exceptions are de-duplicated.
**Why.** Batches fail and get re-run. Re-running must never pay a coupon twice.

### D6 — Economic P&L independent of operations
**Decision.** P&L is computed from trades and cashflow dates, not from cash movements or statuses.
**Why.** A late confirmation is an operational risk, not a P&L event. It also makes P&L deterministic.

### D7 — Own FIX engine instead of QuickFIX
**Decision.** A few hundred lines of encoder, decoder and message builders.
**Why.** Only two message types are needed and no session layer (logon, heartbeats, resend) is in scope.
It also shows how BodyLength and CheckSum actually work. A production system would use a FIX engine
with a session layer.

### D8 — SQLite by default
**Why.** Zero setup for anyone cloning the repository; the code only uses portable SQLAlchemy features,
so PostgreSQL works by changing `TRADEFLOW_DATABASE_URL`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TRADEFLOW_DATABASE_URL` | `sqlite:///./tradeflow.db` | SQLAlchemy URL |
| `TRADEFLOW_FIX_SENDER` | `TRADEFLOW` | SenderCompID (49) |
| `TRADEFLOW_FIX_TARGET` | `CPTYGW` | TargetCompID (56) |
| `TRADEFLOW_FAT_FINGER_TOLERANCE` | `0.10` | VAL-050 threshold |
| `TRADEFLOW_USER` | `system` | Acting user when no `X-User` header is sent |

## Testing strategy

| Level | Files | What it proves |
|---|---|---|
| Domain unit tests | `test_daycount_calendar_schedule.py`, `test_products_pricing.py`, `test_state_machine_validation.py`, `test_fix.py` | Market conventions, pricing identities (par swap = 0), every validation rule, FIX checksums |
| Service tests | `test_trade_service.py`, `test_confirmations.py`, `test_lifecycle.py`, `test_pnl.py` | Business scenarios on a seeded database |
| API tests | `test_api.py` | HTTP contract, status codes, transactions |
| End-to-end | `test_cli_demo.py` | The full demo scenario runs and tells the expected story |

The seeded database is built once per test session and copied for each test (SQLite backup API),
so every test starts from the same state.
