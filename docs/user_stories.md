# User stories and acceptance criteria

Stories are grouped in epics. Each story lists the requirements it implements and the automated tests
that prove it, so that any acceptance criterion can be traced to code.

---

## Epic 1 — Capture and validate

### US-1.1 Capture a trade with market defaults
**As a** trader, **I want** to book a trade with only its economic terms, **so that** booking is fast and
standard dates are never typed by hand.

```gherkin
Scenario: Equity trade booked before a holiday weekend
  Given the trade currency is EUR
  When I book a BUY of 1,000 AURA at 56.60 on Thursday 2 April 2026 without a settlement date
  Then the trade is created with a reference "TF-nnnnnn" in status PENDING, version 1
  And its settlement date is Wednesday 8 April 2026 (Good Friday and Easter Monday are TARGET holidays)

Scenario: Bond trade
  When I book a BUY of 1,000,000 VRDN-4.25-2028 at 101.55
  Then the accrued interest at settlement is computed with ACT/ACT-ICMA
  And the coupon and redemption cashflows after settlement are generated
```
*Requirements:* FR-10 to FR-15 · *Tests:* `test_trade_service.py::TestCapture`

### US-1.2 Stop bad trades before they leave the front office
**As a** middle-office analyst, **I want** each trade checked against business rules, **so that** errors are
caught before the counterparty sees them.

```gherkin
Scenario: Inactive counterparty
  Given the counterparty OLDFIELD is inactive
  When a trade with OLDFIELD is validated
  Then the response is 422 with error VAL-003
  And the trade stays PENDING
  And a VALIDATION_FAILED event is recorded with the findings

Scenario: Suspicious price
  Given the last close of AURA is 56.63
  When a trade at 80.00 is validated
  Then the trade is VALIDATED with warning VAL-050
```
*Requirements:* FR-20 to FR-23 · *Tests:* `test_state_machine_validation.py::TestValidation`,
`test_trade_service.py::TestValidate`, `test_api.py::test_validation_failure_returns_422`

---

## Epic 2 — Amend and cancel

### US-2.1 Amend a trade after a phone call
**As a** trader, **I want** to change a trade's terms, **so that** the system reflects what was agreed.

```gherkin
Scenario: Notional increased after confirmation
  Given a CONFIRMED swap of 10m, version 1
  When I amend the notional to 12m with reason "size up"
  Then the trade is version 2 and back to PENDING
  And the event log shows quantity old=10,000,000 new=12,000,000
  And the v1 cashflows are CANCELLED and new v2 cashflows exist
  And the v1 confirmation is SUPERSEDED
  And the next confirmation is sent as a FIX Replace (487=2) referencing the v1 report

Scenario: Amendment that changes nothing
  When I amend the quantity to its current value
  Then the request is refused
```
*Requirements:* FR-30 to FR-33 · *Tests:* `test_trade_service.py::TestAmendCancel`, `test_api.py::test_amend_cancel_and_versions`

### US-2.2 Cancel a trade
**As a** trader, **I want** to cancel a trade booked by mistake, **so that** it disappears from positions
and the counterparty is told.

```gherkin
Scenario: Cancel a trade already sent to the counterparty
  Given a trade whose confirmation was sent
  When I cancel it with reason "client error"
  Then the trade is CANCELLED
  And a FIX TradeCaptureReport with 487=1 (Cancel) is sent
  And the trade is excluded from positions and from the EOD batch

Scenario: Cancel a settled trade
  Given a SETTLED trade
  When I try to cancel it
  Then the request is refused with 409 Conflict
```
*Requirements:* FR-34, FR-35 · *Tests:* `test_trade_service.py::TestAmendCancel`, `test_lifecycle.py::test_cancelled_trades_are_ignored`

---

## Epic 3 — Confirm with the counterparty

### US-3.1 Electronic confirmation and matching
**As a** middle-office analyst, **I want** confirmations sent and matched automatically, **so that** I only
look at the trades that disagree.

```gherkin
Scenario: Counterparty agrees
  Given a VALIDATED trade
  When I send its confirmation and the counterparty acknowledges with the same quantity, price and settlement date
  Then the trade is CONFIRMED

Scenario: Counterparty booked another price
  When the counterparty acknowledges with price 101.50 instead of 101.55
  Then the confirmation is DISPUTED
  And a CONFIRMATION_MISMATCH exception says "price: ours=101.55 theirs=101.5"
  And the trade stays VALIDATED

Scenario: Counterparty does not know the trade
  When the counterparty rejects with text "Trade unknown"
  Then a CONFIRMATION_REJECTED exception is raised

Scenario: Late answer to an old version
  Given the trade was amended after the confirmation was sent
  When the acknowledgement of the old version arrives
  Then it is refused with 409 Conflict
```
*Requirements:* FR-40 to FR-45, FR-47 · *Tests:* `test_confirmations.py`

### US-3.2 Manual affirmation
**As a** middle-office analyst, **I want** to confirm a trade affirmed by phone, **so that** counterparties
without FIX connectivity can be handled — with a trace.

```gherkin
Scenario: Phone affirmation
  When I confirm a VALIDATED trade manually with comment "Affirmed by phone"
  Then the trade is CONFIRMED
  And the CONFIRM event has method MANUAL and my comment
```
*Requirements:* FR-46 · *Tests:* `test_confirmations.py::test_manual_confirmation`

---

## Epic 4 — End-of-day processing

### US-4.1 Settle confirmed trades
```gherkin
Scenario: Settlement day
  Given a CONFIRMED equity trade settling on 3 June
  When the EOD runs on 2 June
  Then nothing happens
  When the EOD runs on 3 June
  Then the trade is SETTLED and a SETTLEMENT cash movement of -56,600 is recorded

Scenario: Unconfirmed on settlement day
  Given a PENDING trade settling on 3 June
  When the EOD runs on 3 June and again on 4 June
  Then exactly one UNCONFIRMED_AT_SETTLEMENT exception is open
```
*Requirements:* FR-52, FR-53, FR-56 · *Tests:* `test_lifecycle.py`

### US-4.2 Apply fixings and pay coupons
```gherkin
Scenario: Swap floating leg
  Given a settled 5y swap paying fixed and receiving EURIBOR-6M
  When the EOD runs every day until 18 December
  Then the first floating period uses the EURIBOR-6M fixing of 5 June (2 business days before start)
  And its amount is notional x fixing x ACT/360 fraction, paid on 9 December
  And the second period is fixed on 7 December but not yet paid

Scenario: Missing fixing
  Given the EURIBOR-6M fixing of 5 June is missing
  When the EOD runs on 5 June
  Then a MISSING_FIXING exception is raised and the cashflow stays PROJECTED
  When the fixing is loaded and the EOD runs on 9 June
  Then the cashflow is fixed with the loaded value
```
*Requirements:* FR-50, FR-51, FR-54 · *Tests:* `test_lifecycle.py::test_swap_fixings_and_payments`, `test_missing_fixing_then_late_fixing`

### US-4.3 Mature trades
```gherkin
Scenario: Bond redemption
  Given a confirmed bond trade maturing on 30 September 2026
  When the EOD runs until 2 October
  Then the coupon and the redemption are paid and the trade is MATURED
```
*Requirements:* FR-55 · *Tests:* `test_lifecycle.py::test_bond_coupon_redemption_and_maturity`

### US-4.4 Safe re-runs
```gherkin
Scenario: Operations re-run the batch
  Given the EOD already ran for 18 December
  When it runs again for 18 December
  Then no fixing, payment, settlement or cash movement is added
```
*Requirements:* FR-56 · *Tests:* `test_lifecycle.py::test_eod_is_idempotent`

---

## Epic 5 — Positions and P&L

### US-5.1 Explain the P&L
**As a** product controller, **I want** the P&L broken down, **so that** I can explain it to the desk.

```gherkin
Scenario: Partial sale of an equity position
  Given a BUY of 10,000 AURA at 56.60 and a SELL of 4,000 at 51.65
  Then the position is 6,000 at an average cost of 56.60
  And realized P&L is -19,800
  And unrealized P&L is 6,000 x (last close - 56.60)
  And total P&L equals realized + unrealized

Scenario: Bond
  Then total P&L = market value (dirty) + settlement cash + coupons received
  And carry = coupons + accrued now - accrued paid at settlement

Scenario: Swap at par
  Given a swap booked at the par rate of the day
  Then its market value on trade date is zero and its DV01 is positive for the fixed-rate payer
```
*Requirements:* FR-70 to FR-73 · *Tests:* `test_pnl.py`

### US-5.2 Value with missing market data
```gherkin
Scenario: No price, no curve
  Given there is no market data at all
  Then the equity is valued at its last trade price with a warning
  And the bond is valued at its last trade price with a warning
  And the swap is shown with a value of 0 and a warning
```
*Requirements:* FR-74 · *Tests:* `test_pnl.py::test_missing_market_data_warnings`
