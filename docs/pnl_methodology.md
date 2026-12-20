# Positions and P&L methodology

Implementation: [`services/pnl_service.py`](../src/tradeflow/services/pnl_service.py) and
[`domain/pricing.py`](../src/tradeflow/domain/pricing.py).

## 1. Conventions

- **Sign convention.** A positive amount is cash *received* by the book, a negative amount is cash *paid*.
  A long position has a positive quantity. A swap where the book pays fixed has a positive quantity.
- **Trade-date view.** A trade counts in positions from its trade date, whatever its operational status
  (pending, unconfirmed…). Only cancelled trades are excluded. Operations can be late; the economics are not.
- **Valuation date.** Everything is computed "as of" a date: market data is the latest available on or
  before that date, and cashflows are split into *paid* (payment date ≤ as-of) and *future*.
- **Currency.** P&L is reported in trade currency; there is no FX translation in v1.

## 2. The identity behind every number

$$
\text{Total P\&L}(t) = \underbrace{MV(t)}_{\text{what we still hold}} + \underbrace{\sum \text{settlement amounts} + \sum_{\text{pay date} \le t} \text{cashflows}}_{\text{cash exchanged so far}}
$$

If we buy for 100 and the position is now worth 103, the P&L is 103 − 100 = 3. Every product is
valued with this identity, and the breakdown below only explains *where* the total comes from.
Tests check that the breakdown always adds up to the total.

## 3. Equities

- **Market value** = quantity × last close.
- **Average cost method.** Buying increases the position at a weighted average price. Selling
  (reducing the position) realizes P&L against that average; the average does not change. If a trade
  flips the position from long to short (or back), the new average is that trade's price.
- **Realized** = Σ closed quantity × (sale price − average cost).
- **Unrealized** = open quantity × (last close − average cost).
- **Total** = realized + unrealized (carry is zero: dividends are out of scope).

**Worked example (demo, 18/12/2026).** Buy 10,000 AURA at 56.60; sell 4,000 at 51.65; last close 63.9248.

| | Computation | Result |
|---|---|---|
| Position | 10,000 − 4,000 | 6,000 |
| Average cost | unchanged by the sale | 56.60 |
| Realized | 4,000 × (51.65 − 56.60) | −19,800 |
| Unrealized | 6,000 × (63.9248 − 56.60) | 43,949 |
| **Total** | | **24,149** |

## 4. Bonds

Prices are quoted **clean** (without accrued interest) in % of par.

- **Market value** = face × (clean price + accrued interest at as-of) / 100, plus any coupon whose
  accrual period has ended but whose payment date (rolled to a business day) is still in the future.
  After maturity the value is zero, because the redemption has been received in cash.
- **Clean price P&L** uses the average cost method on clean prices (realized and unrealized).
- **Carry** = everything else = coupons received + accrued interest now − accrued interest paid at
  settlement (+ accrued received when selling). It is computed as *total − clean price P&L*, so the
  breakdown always adds up.
- **Missing price.** Falls back to a price computed from the zero curve (PV of future coupons and
  redemption, minus accrued), then to the last trade price. Each fallback is reported as a warning.

**Accrued interest** uses the bond's day count (ACT/ACT-ICMA by default):
accrued = coupon rate × days since last coupon / (frequency × days in the coupon period).

**Worked example (demo).** Buy 5,000,000 VRDN 4.25% semi-annual at 101.55, settlement 05/06/2026,
accrued at settlement 0.76639 (= 2.125 × 66 / 183). Coupon of 106,250 received on 30/09/2026.
On 18/12/2026: clean price 100.9331, accrued 0.92239 (= 2.125 × 79 / 182).

| | Computation | Result |
|---|---|---|
| Clean price P&L (unrealized) | 5,000,000 × (100.9331 − 101.55) / 100 | −30,845 |
| Coupon received | 5,000,000 × 2.125% | 106,250 |
| Accrued now − accrued paid | 5,000,000 × (0.92239 − 0.76639) / 100 | 7,800 |
| Carry | 106,250 + 7,800 | 114,050 |
| **Total** | | **83,205** |

## 5. Interest rate swaps

Each swap is its own position.

- **Cashflows.** Fixed leg: notional × fixed rate × year fraction (30/360 by default). Floating leg:
  notional × (fixing + spread) × year fraction (ACT/360 by default). The fixing is taken
  2 TARGET business days before the start of each floating period.
- **Valuation.** MV = Σ over future cashflows of amount × discount factor. Known amounts (fixed leg,
  floating periods already fixed) are used as they are; unknown floating amounts are projected with
  the forward rate from the curve:

$$
F(t_1, t_2) = \frac{1}{\tau}\left(\frac{DF(t_1)}{DF(t_2)} - 1\right)
$$

- **Realized** = net cashflows exchanged so far; **unrealized** = MV.
- **Par rate** = PV of the floating leg / annuity of the fixed leg; used by validation rule VAL-065.
- **DV01** = MV with all zero rates + 1bp − MV. Positive when the book pays fixed (it gains when rates rise).

### The curve

One zero curve per currency and date: tenors in years, continuously compounded zero rates, linear
interpolation in time, flat extrapolation, ACT/365F time. Discount factor DF(t) = exp(−r(t)·t). The
latest curve on or before the as-of date is used and re-anchored at the as-of date.

> **Simplification.** This is a *single-curve* framework: the same curve discounts and projects.
> Since 2008 the market discounts collateralised swaps on an OIS curve (€STR for EUR) and projects
> EURIBOR on a separate curve. Adding a second curve is listed in the [roadmap](roadmap.md).

## 6. Daily P&L

Daily P&L = Total P&L(as-of) − Total P&L(previous business day), per currency. Because both totals
use the same identity, the daily figure includes market moves, carry, new trades and cashflows.

## 7. Known limitations

| Limitation | Effect |
|---|---|
| No fees, commissions or taxes | P&L slightly overstated vs reality |
| No ex-coupon period | A bond bought just before a coupon is entitled to it |
| No dividends or corporate actions | Equity P&L ignores dividends |
| No FX | Each currency reported separately |
| Single curve, no bootstrapping | Curve points are given directly as zero rates |
| P&L not stored | Recomputed on request; historical P&L depends on historical market data being kept |
