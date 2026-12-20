#!/usr/bin/env bash
# End-to-end walkthrough of the REST API.
# Start the server first:   tradeflow serve --seed --db sqlite:///./walkthrough.db
# Then run:                 bash examples/api_walkthrough.sh
# Requires curl and jq.

set -euo pipefail
API=${API:-http://127.0.0.1:8000}
H=(-H "Content-Type: application/json" -H "X-User: alice")

echo "== 1. Book a 5y EUR swap, paying 2.90% fixed against EURIBOR-6M"
REF=$(curl -s "${H[@]}" -X POST "$API/trades" -d '{
  "product_type": "IRS", "side": "PAY_FIXED", "quantity": 25000000,
  "trade_date": "2026-06-05", "book_code": "RATES-EUR-PAR", "counterparty_code": "BLUEPEAK",
  "currency": "EUR", "irs": {"maturity_date": "2031-06-09", "fixed_rate": 0.029}
}' | jq -r .trade_ref)
echo "Booked $REF"

echo "== 2. Validate"
curl -s "${H[@]}" -X POST "$API/trades/$REF/validate?business_date=2026-06-05" | jq '{ok, errors, warnings}'

echo "== 3. Send the FIX confirmation"
REPORT=$(curl -s "${H[@]}" -X POST "$API/trades/$REF/confirmations?business_date=2026-06-05" | tee /dev/stderr | jq -r .trade_report_id)

echo "== 4. The counterparty affirms (simulator)"
curl -s "${H[@]}" -X POST "$API/simulator/counterparty-ack?business_date=2026-06-05" \
  -d "{\"trade_report_id\": \"$REPORT\"}" | jq '{status, detail}'

echo "== 5. Amend the notional (back to PENDING, version 2)"
curl -s "${H[@]}" -X POST "$API/trades/$REF/amend?business_date=2026-06-08" \
  -d '{"reason": "Client increased size by phone", "quantity": 30000000}' | jq '{trade_ref, status, version}'

echo "== 6. Re-validate, re-confirm (FIX Replace)"
curl -s "${H[@]}" -X POST "$API/trades/$REF/validate?business_date=2026-06-08" > /dev/null
REPORT=$(curl -s "${H[@]}" -X POST "$API/trades/$REF/confirmations?business_date=2026-06-08" | jq -r .trade_report_id)
curl -s "${H[@]}" -X POST "$API/simulator/counterparty-ack?business_date=2026-06-08" -d "{\"trade_report_id\": \"$REPORT\"}" | jq -r .status

echo "== 7. Run the end-of-day batch until 18 December"
curl -s "${H[@]}" -X POST "$API/eod/run-range?start=2026-06-05&end=2026-12-18" \
  | jq '[.[] | select(.settled != [] or .fixings_applied > 0 or .payments_processed > 0)]'

echo "== 8. Cashflows, audit trail, P&L"
curl -s "$API/trades/$REF/cashflows" | jq '.[0:4]'
curl -s "$API/trades/$REF/events" | jq -r '.[] | "\(.business_date)  v\(.version)  \(.event_type)  \(.from_status) -> \(.to_status)  by \(.created_by)"'
curl -s "$API/pnl?as_of=2026-12-18&book=RATES-EUR-PAR" | jq '{total_pnl, daily_pnl, positions: [.positions[] | {instrument, market_value, dv01, total_pnl}]}'
curl -s "$API/exceptions" | jq .
