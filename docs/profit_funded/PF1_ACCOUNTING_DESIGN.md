# PF1 — Deterministic Theoretical-Average Accounting (design & decisions)

Status: IMPLEMENTING. Part of the profit-funded adaptive position-management program (PF0–PF16).
Recovery checkpoint before this work: git tag `pre-pf1-profit-funded-baseline` @ `6c11bc4`.

## Purpose

`cengine/profit_funded/` is a **strictly additive, default-off, shadow-safe** package. PF1 delivers the
canonical per-lifecycle accounting object `PositionLedger`: a deterministic, event-driven fold over an
ordered stream of executed events (fills, splits, dividends, corporate actions). It **submits no orders
and never touches the native C++ RiskEngine or any live order path.** It is the accounting foundation that
PF2+ (state machine, sizing, harvesting, reloading, Bayesian, RL, ATLAS) build on.

This promotes the correct-but-float research prototype `market_research/research_v12/campaign.py` into
exact-integer production code. The prototype is preserved as research evidence and is not imported.

## Monetary units & arithmetic (deterministic)

- **Quantity:** `cengine.quantity.Quantity` — signed int64 count of nano-units (`QUANTITY_SCALE = 1e9`,
  9 dp). Exact; never float. Authoritative broker quantities parsed with `Quantity.parse` (rejects >9dp).
- **Money / price:** integer **money-ticks**, `MONEY_SCALE = 10_000` ticks per dollar — mirrors the
  engine-wide `DEFAULT_PRICE_SCALE = 10_000`. A drift-guard test asserts equality with the canonical
  constant. $1.00 = 10_000 ticks; minimum representable money is $0.0001.
- **Fill notional:** `quantity.notional_ticks(price_ticks)` — exact arbitrary-precision `shares × price`,
  rounded `ROUND_HALF_UP` to an integer money-tick at the monetary boundary. This single rounding is the
  only money-rounding and is deterministic. Fractional-share multiplication therefore has one documented,
  reproducible rounding rule.
- **Theoretical average** is held as an exact `fractions.Fraction` (money-ticks per share) internally and
  converted to an integer price-tick only at presentation (`*_ticks(rounding=ROUND_HALF_UP)`).
- **Overflow:** quantities are int64-checked by `Quantity`; money-ticks are Python arbitrary-precision ints
  (cannot overflow) and are only range-checked when crossing a fixed-width boundary (none in PF1).

## State (exact integers)

Per active lifecycle: `remaining_quantity` (Quantity); `remaining_cost_basis_ticks`;
`cumulative_net_realized_ticks` and `cumulative_gross_realized_ticks`;
`total_purchase_expenditure_ticks` (buy notional **+ buy fees**);
`total_net_sale_proceeds_ticks` (sell notional **− sell fees**);
dividends `receivable_ticks` / `paid_ticks` (keyed by dividend id); campaign `peak_total` / `trough_total`
(MFE/MAE in total-P&L); `first_entry_units` (tester marker); age / fill history; `closed`; `quarantined`.

## Core identities (asserted after every accepted event)

```
theoretical_average  B = (remaining_cost_basis − cumulative_net_realized) / remaining_qty
reconciliation (cash) B'= (purchase_expenditure − net_sale_proceeds)   / remaining_qty
```

**Conservation invariant (exact, integer):** `remaining_cost_basis − cumulative_net_realized ==
purchase_expenditure − net_sale_proceeds`, hence `B == B'` **exactly** (no float tolerance). This holds for
*any* rounding of the per-sell cost-basis-removed term `D`, because `ΣD` cancels between the two sides.
`D` only affects the realized-vs-remaining **presentation** split, never `B`, total P&L, or reconciliation.
Decision: `D = round_half_up(remaining_cost_basis × sold_units / remaining_units)`, remainder stays in basis.

`economic_break_even = B − entitled_dividends / remaining_qty` (incorporates dividend income, trading `B`
does not). `net_unrecovered_capital = purchase_expenditure − net_sale_proceeds` (trading). `capital_recovery
_fraction = net_sale_proceeds / purchase_expenditure`. A **negative** B is valid (capital over-recovered via
realized trading profit) and **never** implies the position is risk-free: `market_exposure = remaining_qty ×
mark` and potential downside remain tracked and subject (in PF6+) to independent risk controls.

## Events (idempotent, journaled, replayable)

All events carry `event_id` (idempotency key), `sequence` (deterministic total order), `timestamp_ns`.
- `Fill(side='buy'|'sell', quantity, price_ticks, fee_ticks=0)` — long-only; a sell may not exceed remaining.
  Buy → weighted-avg basis add; sell → realize at average cost (no double count), net of fee.
- `Split(numerator, denominator, cash_in_lieu_price_ticks=None)` — forward/reverse. **Aggregate cost basis,
  realized P&L and net unrecovered capital are preserved**; only per-share basis and quantity rescale
  (`new_qty = old × num/den`, exact rational). Reverse-split fractional remainder: if a CIL price is given,
  floor to whole shares and pay cash-in-lieu for the fractional remainder (treated as a basis-reducing sale);
  otherwise keep the exact fractional nano-share quantity.
- `Dividend(dividend_id, per_share_ticks, action='accrue'|'pay')` — accrue adds a **receivable** (entitled,
  **not** buying power) on current held shares; pay moves that receivable → **paid** cash. Entitled =
  receivable + paid feeds `economic_break_even`; only paid is ever buying-power-eligible.
- `UnsupportedCorporateAction(action_type, reason)` — merger/spinoff/delisting/etc. **quarantines** the
  lifecycle: exposure-increasing events (buy/add) are blocked until a `ResolveQuarantine` event clears it.

**Idempotency / conflict:** a repeated `event_id` with identical content is a no-op; a repeated `event_id`
with **different** content is a conflicting-duplicate → raises (mirrors the engine's conflict-quarantine
sink). **Ordering:** `from_events` validates strictly increasing `sequence`. **Restart/replay:**
`PositionLedger.from_events(symbol, events)` is a pure fold; replaying a journaled event list reconstructs
byte-identical state.

## Broker reconciliation

`reconcile_against_broker(broker_quantity, broker_avg_entry_price_ticks, price_tolerance_ticks)` returns a
result distinguishing internal **economic** cost basis from the brokerage-reported figure (which differs by
lot method, fees, and rounding). Quantity must match **exactly**; average price may differ within tolerance.
A divergence is **reported, never silently written over** lifecycle history.

## Historical-simulation guard

When fed split/dividend-**adjusted** historical bars, raw corporate-action events must not be applied too
(double counting). The ledger exposes an `adjusted_data` mode flag recorded on construction; callers in PF10
select raw-events-on-unadjusted-data XOR no-events-on-adjusted-data. (Enforcement lands with PF10; PF1
records the flag and documents the contract.)

## Module layout

- `cengine/profit_funded/__init__.py` — package doc, version, default-off declaration, public exports.
- `cengine/profit_funded/events.py` — `MONEY_SCALE`, event dataclasses.
- `cengine/profit_funded/ledger.py` — `PositionLedger`, `ReconciliationResult`.
- `tests/profit_funded/` — basic, costs, corporate-actions, integrity, and seeded property tests.

## Explicitly out of PF1 scope (later milestones)

Order submission, position state machine (PF2), sizing/scaling/harvesting/reloading (PF3–PF7), Bayesian
(PF8), ATLAS/PEAO wiring (PF9), simulation replay enforcement (PF10), RL (PF11). Full merger/spinoff
*accounting* (vs quarantine) deferred; delisting liquidation modeled only as a terminal sale by the caller.
