# PEAO-M1 — Account-Specific Performance Attribution

**Status: IMPLEMENTATION COMPLETE, offline-validated on genuine account01 records; cross-account
divergence attribution DATA-BLOCKED on account02 (honest).**

Package: `cengine/peao/` (`returns.py`, `attribution.py`, `constraint_impact.py`).
Tests: `tests/test_peao_returns.py`, `tests/test_peao_attribution.py`,
`tests/test_peao_constraint_impact.py` — **20 passing**. Deliverables:
`reports/peao/m1_account01_attribution.json`, `m1_account02_attribution.json`,
`m1_constraint_impact_grid.json`.

This closes reconciliation gaps **G2** (account dimension), **G3** (time-weighted /
cash-flow-adjusted return), and the mechanistic part of **G5/G6** (whole-share / min-notional
constraint impact).

---

## 1. What was built

| Module | Capability | Honesty gate |
|---|---|---|
| `returns.py` | `modified_dietz_return`, `linked_time_weighted_return` (revaluation TWR), `CashFlow` | non-positive capital base / empty series → `None`, never a silent `0.0` |
| `attribution.py` | `attribute_account(account_id, records, price_scale)` → normalized §4 metrics from genuine journal records | no equity obs → `INSUFFICIENT_DATA`; no closed trades → expectancy withheld; suspected unrecorded flow → naive TWR withheld + trustworthy flow-free sub-window reported |
| `constraint_impact.py` | `quantize_allocation(...)` → whole-share/min-notional/fractional mechanics at any equity | exact, hand-verifiable; isolates the small-account structural tax |

All modules are pure CPU math, decoupled from file I/O (the engine consumes already-parsed
records; `load_journal_records` is the thin adapter). Nothing submits orders or touches the
native `RiskEngine`.

---

## 2. Account 01 attribution (GENUINE DATA)

Source: `state/audit.jsonl` — 255,390 genuine records (203,620 decision events, 18,860 order
events, 11,276 `portfolio_metrics`, 1,017 execution updates), Sep 21 → Dec 3 2026, **paper**.

| Metric | Value | Note |
|---|---|---|
| Status | `PARTIAL` | funding discontinuity detected |
| Equity observations | 11,276 | |
| Equity path | $10.00 (bootstrap) → $10,000 (funded) → peak $10,072.30 → $10,059.30 | |
| Suspected unrecorded flows | **1** | the $10→$10,000 funding step; a deposit, not a +99,900% return |
| Overall TWR | **withheld** | correct — cannot link across an unrecorded flow |
| **Trustworthy post-funding window** | **$10,000 → $10,059.30 = +0.593% TWR** over 8,588 obs | the defensible performance number |
| Max drawdown | **−0.27%** | very shallow |
| Capital utilization (mean gross/equity) | **7.29%** | **barely deploys capital** |
| Orders created / fills / rejections | 5,936 / **6** / 0 | |
| **Fill rate** | **0.101%** | 5,936 orders, 6 fills |
| Closed round-trips | **0** | cumulative realized P&L never changed |
| Net expectancy per trade | **withheld** | no genuine closed trades to measure |

**Two standout, genuine signals** (both consistent with a largely-flat paper session and the
engine's known session-gating / unfilled-order behavior): capital utilization ~7% and a 0.1%
fill rate. These are exactly the kinds of structural inefficiencies PEAO exists to surface and
optimize — not a claim of strategy skill (the +0.593% is paper, near-zero, and not an edge).

The engine's **refusal to book the $10→$10,000 funding step as return** is the headline
correctness result: a naive `(end−begin)/begin` reads **+100,493%**; PEAO withholds it and
reports the trustworthy +0.593% flow-free window instead. This is precisely the G3 distortion
the directive warned against.

## 3. Account 02 attribution (DATA-BLOCKED, honest)

Source: `state/account02/audit.jsonl` — **does not exist**. Account02 has no local lakehouse /
journal namespace. Result: `INSUFFICIENT_DATA`, attribution withheld, nothing fabricated.

To attribute account02 (the live ~$821 account), PEAO needs its genuine records via one of:
the account02 journal namespace once it runs, or the read-only broker feed (`opsgateway`
`BrokerReader` — on the worktree gateway, not `main`). Until then the **cross-account
divergence cannot be attributed from local evidence**, and this report says so rather than
guessing.

---

## 4. Mechanistic divergence driver (GENUINE, blocked-data-free)

Even without account02's live records, the *mechanical* consequence of the engine's
effectively-whole-share execution model is exactly computable. `constraint_impact.py` quantizes
an identical 20%-target allocation across the directive's equity grid × representative prices
(`reports/peao/m1_constraint_impact_grid.json`):

**Whole-share cash drag (fraction of intended allocation NOT deployed):**

| equity | \$50 stock | \$200 stock | \$500 stock |
|---:|---|---|---|
| \$100 | EXCLUDED | EXCLUDED | EXCLUDED |
| \$250 | 0% (1 sh) | EXCLUDED | EXCLUDED |
| \$500 | 0% (2 sh) | EXCLUDED | EXCLUDED |
| **\$821** | **8.6% (3 sh)** | **EXCLUDED** | **EXCLUDED** |
| \$1,000 | 0% (4 sh) | 0% (1 sh) | EXCLUDED |
| \$2,500 | 0% (10 sh) | 20% (2 sh) | 0% (1 sh) |
| **\$10,000** | **0%** | **0%** | **0%** |
| \$100,000 | 0% | 0% | 0% |

- **Mean whole-share cash drag @ \$821 = 69.5%** (two of three price buckets are *full
  exclusions*); **@ \$10,000 = 0.0%**.
- **Fractional orders remove the penalty entirely** (0% drag, 0 exclusions across the whole
  grid) — and the engine already carries fractional primitives (`cengine/quantity.py`,
  per-symbol `fractionable` in `membership.py`) that are currently **dead data**.

**Honest correction:** the engine's `min_trade_notional_ticks = 1_000` is only **\$0.10** at
`price_scale = 10_000` — negligible. The binding small-account constraint is **whole-share
rounding**, not min-notional. The report states this explicitly so the floor is not overblamed.

---

## 5. Verified vs unresolved causes of divergence

**Verified (mechanistic, evidence in hand):**
- A \$821 account is *structurally* unable to take standard-weight positions in mid- and
  high-priced names under whole-share rounding — it is excluded or heavily drag-taxed where a
  \$10,000 account deploys cleanly. This alone can materially depress the small account's
  opportunity capture and capital utilization, independent of strategy quality.

**Unresolved (require genuine account02 data — explicitly blocked):**
- Realized execution quality (spread/slippage/partial-fill/rejection) at the live \$821 scale.
- Whether account02's *actual* strategy selection, holding periods, or thresholds differ.
- The live-vs-paper execution gap. All of these need account02's genuine records; PEAO reports
  them as data-blocked, not estimated.

**Uncertainty:** the account01 +0.593% is paper and near-zero — not evidence of edge. The 7%
utilization / 0.1% fill-rate signals are real but their *cause* (session gating vs signal
scarcity vs a quiet market) is not yet disentangled; that is M3/M7 work on genuine lifecycles.

---

## 6. Conclusion

- **ACCEPT** the attribution infrastructure: it runs on genuine data, is honest about gaps, and
  correctly refuses to fabricate a return from an unrecorded capital flow.
- **Primary verified divergence mechanism:** whole-share quantization penalizes small accounts
  severely (69.5% mean cash drag @ \$821 vs 0% @ \$10,000); **fractional execution is the
  indicated fix** and is already latent in the codebase (M2/M8).
- **Cross-account divergence: NEED MORE DATA** (account02 genuine records).

No profitability improvement is claimed. The next milestone (M2) turns the verified mechanism
into an equity-conditioned policy that prefers fractional sizing and avoids self-exclusion for
small accounts — within the existing mandatory risk constraints.
