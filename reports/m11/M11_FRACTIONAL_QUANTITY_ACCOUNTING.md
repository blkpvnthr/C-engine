# M11.4 — Canonical Fractional Quantity Accounting

**Status: FOUNDATION validated. Pervasive integration staged (see §Remaining).** This checkpoint
delivers the canonical fixed-point quantity representation, validated end-to-end across the
Python↔native-C++ boundary, plus the complete inventory, provider-precision evidence and numerical
capacity analysis that the full migration depends on. The pervasive int→Quantity field replacement,
native RiskEngine limit rescaling, DuckDB data migration and full-pipeline fractional integration are
a documented staged plan — they are deliberately NOT done in one pass because doing so hastily would
break the 1,811-test baseline and risk mis-scaling the native risk limits (a silent risk-control
weakening), which the mission and the directive both forbid.

Checkpoint: commit `fa0cfbc`, tree `75b6c41`, tag `m11-fractional-quantity-foundation-local`, built
on `m11-execution-durability-validated-local` (`7e1617d`, unmoved). Full regression **1840 passed /
19 skipped / 0 failed** (1811 baseline + 29 new; purely additive). Native isolated rebuild clean.

## 1. Provider precision evidence (§4, authoritative Alpaca docs)

| Asset class | `qty` decimals | Over-precision behavior | Notional | Constraints | Source |
| --- | --- | --- | --- | --- | --- |
| Fractional equity | **9** | **truncated** toward zero | 2 dp USD | `fractionable=true` only; no fractional short; market+DAY (docs conflict — treat conservatively) | docs.alpaca.markets/us/docs/fractional-trading, /reference/postorder |
| Crypto | **9** (`0.000000001`) | — | yes | per-pair `min_order_size`; $200k/order | /docs/crypto-trading-1 |
| Non-fractionable equity | **0** (integer) | — | no | integer qty only | /reference/getassets |
| Options | **0** (integer contracts) | — | no | integer; **execution disabled in C-Engine** | /docs/options-trading-overview |

`qty` travels as a **decimal string** on the wire; fills/positions return decimal strings. **The
documented maximum is 9 decimal places for both fractional equity and crypto** → the canonical scale.
Not independently confirmable from the formal spec (treated conservatively): fractional *position*
decimal count (9 implied by support/forum, not schema); a universal max equity qty; the fractional
order-type matrix (guide vs API reference disagree).

## 2. Complete quantity inventory (§3)

Every quantity in the system today is an **integer count of WHOLE SHARES** — Python `int`, native C++
`std::uint64_t`, DuckDB `BIGINT`; prices are already scaled int "ticks" (scale 10,000). There is no
Decimal/scaled/string quantity anywhere. Highlights (file:line in the full agent inventory, folded
into the migration plan below):

- **Python (~40 fields, ~15 files):** `OrderIntent.quantity`, `ExecutionUpdate.{cumulative_filled,last_fill}_quantity`, `ManagedOrder.*`, `ExecutionAcceptance.{incremental_quantity,cumulative_accepted}`, `Position.{quantity,strategy_quantities,unattributed}`, `StrategyInventory.quantity`, reservations/capital/metrics/portfolio_state quantities. Hard fractional-fill **reject** at `cengine/execution.py:225-231`. Truncation/rounding sites: `trade.py:628/630` `int()`, `trade.py:3452/3456` `//`, `portfolio_optimizer.py:204/224`, `protective_exit.py:139`, `cengine/execution.py:158/269/270` `int(float(...))`.
- **Native C++:** quantity `std::uint64_t` (unscaled count), position `std::int64_t`, price int64 ticks; notional/limits guarded by `safe_mul_u64`/`safe_add_u64`/`safe_project_position`/`abs_i64_to_u64` (risk_engine.cpp). pybind maps uint64↔int and **rejects a Python float** (no silent truncation). `RiskLimits`/`AmendmentRiskRequest` are NOT bound to Python.
- **Persistence:** BIGINT quantity columns with **no per-value scale tag**; `execution_acceptances.cumulative_accepted` is a PK AND the idempotency predicate (lockstep with `execution_projection_state`); the JSONL journal is SHA-256-checksummed, so legacy quantities are frozen at scale 1. HDF5 is market-data only. No external BLKPVNTHR.OS contract exists.

## 3. Selected representation (§5) and interface contract (§7)

**Canonical scale = 1e-9 (nano-units): a quantity is a signed integer count of `QUANTITY_SCALE =
1_000_000_000` sub-units per share/coin (9 decimal digits).** Chosen from the provider contract (the
documented 9-dp maximum), not for convenience; mirrors the engine's integer price-tick convention.
Carried as **int64** so it round-trips losslessly through the native C++ `int64_t` and DuckDB
`BIGINT`. Binary float is never an authoritative quantity.

- Python `cengine.quantity.Quantity` and native `trading::Quantity` (`quantity/quantity.hpp`) are the
  ONE shared representation. **`parse` is exact** (rejects >9 dp as `UnsupportedQuantityPrecision`,
  rejects float/non-finite) — an authoritative broker quantity is never distorted. **`quantize` is the
  separate, explicit order-sizing operation** (truncate toward zero by default, matching the venue);
  an authoritative fill is never rounded to a sizing increment. `from_float_checked` is the only
  float entry and requires explicit opt-in (analytical→economic boundary).
- Conversions: `to_units()` (lossless wire form for native/DuckDB), `to_string()` (decimal string for
  the provider wire), `whole_shares_toward_zero()` (integer-only venues), `to_decimal()`.
- `notional_ticks(price_ticks)` computes shares×price in Python arbitrary-precision integers (cannot
  overflow), round-half-up to an integer tick at the monetary boundary.

## 4. Numerical capacity + arithmetic safety (§6)

- int64 range used; **INT64_MIN is excluded by construction** so `-x` and `abs(x)` can never overflow
  (both Python and C++). `_MAX_UNITS = 2**63 - 1`.
- **Max representable quantity = (2**63 − 1)/1e9 ≈ 9.22e9 shares** — beyond any documented broker
  position limit.
- `+`/`−` are checked and raise (`QuantityOverflow` / `QuantityError`) rather than wrapping. C++ uses
  an `__int128` intermediate then `narrow()` range-check.
- Notional (quantity × price) is computed in a wider domain (Python bigint; C++ `__int128`) so the
  product itself cannot overflow; the result is range-checked where it must narrow to int64.
- **Overflow agreement is tested on both sides** (values beyond int64 → `TypeError` at the pybind arg
  boundary; in-range-but-out-of-Quantity → `ValueError` — both reject).

## 5. Python↔native integration + stale-binary verification (§8, §16-18)

Native `trading::Quantity` is bound to Python and rebuilt in an **isolated** `build-m11/` dir (CPU-only,
`-DCENGINE_COMPILE_METAL=OFF`) that never clobbers the shared-venv `.so`. The round-trip test
(`tests/test_quantity_native.py`) loads that isolated `.so` **in a clean subprocess by explicit path
and asserts the loaded module's `__file__` is the isolated build** — satisfying the §8 requirement to
verify the extension originates from the intended build, not a stale installed binary (a hazard
confirmed real: the editable skbuild finder shadows `sys.path` for the top-level module). Python and
C++ agree on units / `from_shares` / `to_string` / arithmetic / overflow / `notional_ticks` over
10,000+ seeded random cases.

## 6. Numerical regression tests (§16 items 1-18)

`tests/test_quantity.py` (28) covers items 1-17: exact whole/fractional parse, smallest increment,
unsupported-precision rejection (not silent rounding), negative/zero, non-finite/malformed/float/bool
rejection, exact decimal round-trip, repeated fractional addition (exact — a float would drift),
subtraction, comparison, max representable, positive/negative/INT64_MIN overflow, intermediate-notional
no-overflow, notional calculation, explicit rounding/quantize policies; plus seeded property tests
(add/sub inverse + commutativity, parse round-trip, notional-vs-Decimal), **seed 20261204**.
`tests/test_quantity_native.py` (1) covers item 18 (Python/native round-trip) + §8.

Items 19-36 (fractional partial/duplicate/out-of-order/reversal fills, fractional unattributed /
protective liquidation / residual, native risk rejection at fractional limits, fractional buying
power, DuckDB round-trip + legacy migration + ambiguous-unit rejection, HDF5/Parquet round-trip,
restart reconstruction, subprocess crash recovery, account isolation, DIA regression) are
**integration-level** and depend on the staged field migration below — see §Remaining.

## 7. Remaining migration (the pervasive, staged work — NOT done this cycle, and why)

A complete fractional system requires changing the quantity TYPE across the whole pipeline. This was
deliberately staged rather than rushed:

1. **Python field replacement:** `int` → `Quantity` across the ~40 fields above (OrderManager,
   ExecutionUpdate, ExecutionAcceptance, PositionBook, StrategyStateBook, reservations, metrics,
   sizing). Every `qty * price_ticks` site must become `Quantity.notional_ticks(price)` (which
   descales), or the magnitudes shift by 1e9. The `execution.py:225-231` fractional reject becomes a
   `Quantity.parse(decimal_string)`; `str(intent.quantity)` becomes `quantity.to_string()`.
2. **Native RiskEngine rescaling (the dangerous part):** making quantity scaled means
   `notional = quantity × price_ticks` carries a combined scale; EVERY limit constant
   (`max_order_quantity`, `max_*_position`, `max_gross_exposure_ticks`, `buying_power_ticks`
   comparisons) and `safe_notional` must be rescaled in lockstep, or the engine silently rejects
   everything (or, worse, under-rejects). **Getting this wrong weakens risk controls** — it demands a
   dedicated TDD pass with fractional-limit tests (§16 items 27-28), not a hasty edit. Rebuild the
   extension in isolation and re-run the full native suite.
3. **DuckDB `_V4` migration:** rescale `positions/orders/fills/protective_exits.quantity` and the PK
   columns `execution_acceptances.cumulative_accepted` + `execution_projection_state.cumulative_accepted`
   **in lockstep** (both are PKs), via a registry `_V4` + a `SCHEMA_VERSION` bump that fail-closes
   pre-M11.4 DBs (the ambiguity tripwire, since scale is carried only by the version string). Legacy
   JSONL-journal quantities stay frozen at scale 1 (checksummed) — readers must branch on record era.
   Isolated DBs only; **no production migration**.
4. **Test migration:** ~hundreds of tests assert integer shares; the int-compatible `Quantity`
   equality reduces churn but field-type changes still require a bounded, documented test migration to
   keep the baseline green.
5. **Integration tests (§16 items 19-36)** + fractional crash recovery (§15) + archive compatibility
   (§14) layer on top of 1-4.

Order-sizing quantization rule (§7, decided): sizing policies quantize to the asset's increment with
`quantize(..., ROUND_DOWN)` (truncate toward zero, matching the venue); authoritative broker fills are
`parse`d exactly and **never** quantized.

## 8. Limitations

- Foundation only: the representation is validated and native-integrated, but not yet threaded through
  the live economic pipeline or persistence (staged above).
- At the native boundary, the installed **venv `.so` was not rebuilt** (only the isolated `build-m11`);
  installing the `Quantity` binding into the venv requires a native rebuild (`pip install -e .` or the
  documented cmake install).
- The quantity-scale decision is final (1e-9); the native risk-limit rescaling is the highest-risk
  remaining step and is intentionally gated behind a dedicated fractional-limit test pass.
