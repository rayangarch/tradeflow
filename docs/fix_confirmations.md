# FIX trade confirmations

TradeFlow ships a small FIX 4.4 engine with no third-party dependency
([`fix/message.py`](../src/tradeflow/fix/message.py)): it computes `BodyLength (9)` and `CheckSum (10)`
on the way out and checks both on the way in. Messages can be read with the SOH delimiter or with `|`
(convenient for logs and tests).

## 1. Message flow

```mermaid
sequenceDiagram
    autonumber
    participant MO as Middle office
    participant TF as TradeFlow
    participant CP as Counterparty
    MO->>TF: POST /trades/{ref}/confirmations
    TF->>CP: TradeCaptureReport 35=AE, 487=0 (New), 571=TF-000002-V1
    CP-->>TF: TradeCaptureReportAck 35=AR, 939=0, 31=101.50
    Note over TF: Match qty / price / settl. date → price differs
    TF->>TF: confirmation DISPUTED + CONFIRMATION_MISMATCH exception
    MO->>TF: (counterparty fixes its booking) re-send
    TF->>CP: 35=AE, 487=2 (Replace), 571=TF-000002-V1-R2, 572=TF-000002-V1
    CP-->>TF: 35=AR, 939=0, economics match
    TF->>TF: trade CONFIRMED
```

## 2. Report identifiers and transaction types

| Situation | `TradeReportID (571)` | `TradeReportTransType (487)` | `TradeReportRefID (572)` |
|---|---|---|---|
| First confirmation | `TF-000002-V1` | `0` New | — |
| Re-send of the same version (after dispute / rejection) | `TF-000002-V1-R2` | `2` Replace | previous report id |
| After an amendment (version 2) | `TF-000002-V2` | `2` Replace | previous report id |
| Cancellation | `TF-000002-V1-CXL` | `1` Cancel | previous report id |

The counterparty must echo `571` in its acknowledgement; it is how TradeFlow finds the original report.

## 3. Outbound `TradeCaptureReport (35=AE)` — field mapping

| Tag | Field | Equity | Bond | Swap |
|---|---|---|---|---|
| 49 / 56 | SenderCompID / TargetCompID | `TRADEFLOW` / `CPTYGW` (configurable) | same | same |
| 34 | MsgSeqNum | Outbound counter | same | same |
| 52 | SendingTime | UTC, `YYYYMMDD-HH:MM:SS.sss` | same | same |
| 571 | TradeReportID | see §2 | same | same |
| 487 | TradeReportTransType | see §2 | same | same |
| 856 | TradeReportType | `0` Submit | same | same |
| 17 | ExecID | Trade reference | same | same |
| 55 | Symbol | Ticker | Bond symbol | `IRS-<index>` |
| 48 / 22 | SecurityID / Source | ISIN / `4` | ISIN / `4` | — |
| 167 | SecurityType | `CS` | `CORP` | `IRS` ¹ |
| 541 | MaturityDate | — | Bond maturity | Swap maturity |
| 223 | CouponRate | — | Coupon in % | — |
| 32 | LastQty | Shares | Face amount | Notional |
| 31 | LastPx | Price | Clean price (% of par) | Fixed rate in % |
| 75 / 64 | TradeDate / SettlDate | ✓ | ✓ | ✓ (settlement = spot) |
| 15 | Currency | ✓ | ✓ | ✓ |
| 916 / 917 | StartDate / EndDate | — | — | Effective / maturity date |
| 699 | BenchmarkSecurityID | — | — | Floating index, e.g. `EURIBOR-6M` |
| 218 | Spread | — | — | Floating spread in bp |
| 381 | GrossTradeAmt | qty × price | face × clean / 100 | — |
| 552 | NoSides | `1` | `1` | `1` |
| 54 | Side | `1` Buy / `2` Sell | same | `1` = pay fixed, `2` = receive fixed ² |
| 37 | OrderID | Trade reference | same | same |
| 1 | Account | Book code | same | same |
| 453 / 448 / 447 / 452 | Parties | Counterparty LEI, source `N`, role `17` (contra firm) | same | same |
| 159 | AccruedInterestAmt | — | Accrued in currency | — |
| 118 | NetMoney | Settlement amount | Clean + accrued | — |

¹ `IRS` is a FIX 5.0 SP2 value used here inside a 4.4 envelope.
² Convention chosen for this project: the payer of the fixed leg "buys" the swap.

## 4. Inbound `TradeCaptureReportAck (35=AR)`

| Tag | Field | Use |
|---|---|---|
| 571 | TradeReportID | Links the ack to our report (mandatory) |
| 939 | TrdRptStatus | `0` Accepted, `1` Rejected |
| 751 / 58 | TradeReportRejectReason / Text | Rejection reason |
| 32 / 31 / 64 | LastQty / LastPx / SettlDate | Counterparty's economics, compared with ours |

## 5. Matching rules

On an accepted acknowledgement, TradeFlow compares the counterparty's values with the report it sent:

| Field | Tolerance |
|---|---|
| Quantity (32) | 1e-6 relative |
| Price / rate (31) | 1e-6 relative |
| Settlement date (64) | exact |

| Outcome | Outbound confirmation | Trade | Exception |
|---|---|---|---|
| Accepted, all fields match | `AFFIRMED` | → `CONFIRMED` | — |
| Accepted, a field differs | `DISPUTED` | stays `VALIDATED` | `CONFIRMATION_MISMATCH` with the differences |
| Rejected | `REJECTED` | stays `VALIDATED` | `CONFIRMATION_REJECTED` with the reason |
| Ack for a superseded / already answered report | unchanged | unchanged | request refused (409) |
| Ack of a cancellation (`-CXL`) | `AFFIRMED` | unchanged (already `CANCELLED`) | — |

## 6. Example (bond, from the demo)

Outbound, `|` shown instead of SOH:

```text
8=FIX.4.4|9=347|35=AE|49=TRADEFLOW|56=CPTYGW|34=2|52=20260603-14:02:11.412|571=TF-000002-V1|487=0|856=0|
17=TF-000002|55=VRDN-4.25-2028|48=XS0VRDN42528|22=4|167=CORP|541=20280930|223=4.25|32=5000000|31=101.55|
75=20260603|64=20260605|15=EUR|381=5077500|552=1|54=1|37=TF-000002|1=FI-CREDIT-PAR|453=1|
448=529900NORDHAVEN00001|447=N|452=17|159=38319.67|118=5115819.67|10=139|
```

Inbound acknowledgement with a different price, which produces a dispute:

```text
8=FIX.4.4|9=133|35=AR|49=CPTYGW|56=TRADEFLOW|34=1|52=20260603-14:02:13.005|571=TF-000002-V1|487=0|
17=TF-000002|939=0|32=5000000|31=101.5|64=20260605|10=214|
```

## 7. Trying it in the API

1. `POST /trades/{ref}/confirmations` → note `trade_report_id`.
2. Either paste a raw message into `POST /confirmations/inbound`, or use
   `POST /simulator/counterparty-ack` with `{"trade_report_id": "...", "override_px": 101.5}` to play
   the counterparty (`"accepted": false` to reject).
3. `GET /trades/{ref}/confirmations` shows every message, raw and decoded (`readable`).
