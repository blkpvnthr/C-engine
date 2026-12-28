# PEAO-M0 — Architecture Reconciliation

**Portfolio Equity Adaptive Optimizer (PEAO) — existing-architecture audit and integration plan.**

Status: **M0 COMPLETE** (reconciliation + baseline). Branch `feature/peao`, recovery tag
`pre-peao-m0-baseline@3274bca`. Baseline regression: **1908 passed / 1 skipped / 0 failed**
(`reports/peao/m0_baseline_regression.json`).

This document is the authoritative answer to directive §3: existing capabilities, missing
capabilities, integration points, ownership boundaries, data dependencies, performance
constraints, required migrations, and the must-not-change list. It is evidence-based — every
claim carries a `file:line` or a named search that produced it.

---

## 0. Executive reconciliation thesis

**C-Engine is not missing an optimizer. It is missing an *equity dimension* and an *account
dimension* on the optimizer it already has.**

There is already a mature, governed, closed-loop meta-optimizer (`cengine/optimization/`,
"Milestone 6B"): attribution → data-sufficiency gate → hypotheses → bounded OOS search
(random / grid / successive-halving / TPE) → independent economic evaluation with hard risk
gates → champion/challenger + a strict maturity state machine → persistent memory ledger →
**shadow-only** promotion (live requires explicit operator approval). It reuses the M5
lakehouse and the M6 learning layer, and it honestly reports **`INSUFFICIENT_DATA`** because
no genuine closed-position outcomes exist yet.

Therefore PEAO is defined as a **strictly-additive extension** that:

1. Introduces **portfolio equity, buying power, and per-account execution constraints as
   first-class conditioning variables** — these appear *nowhere* in the current observation,
   the five search spaces, or the economic objective.
2. **Scopes attribution, policy, and optimization memory per account**, reusing the hard
   per-account isolation that already exists in `cengine/instance_config.py`.
3. Adds the two genuinely-missing measurement primitives: **time-weighted / cash-flow-adjusted
   return** (absent repo-wide) and a **multi-initial-equity simulation sweep** (the backtest
   harness already takes `initial_capital`; only the sweep + small-account realism is missing).

PEAO must **extend** `cengine/optimization/`, `cengine/learning/`, `cengine/portfolio_*`, the
`alpha/portfolio_replay.py` harness, and the `opsgateway/` read-only API — never fork them.

---

## 1. Existing capabilities (what already does equity- or capital-dependent work)

### 1.1 The autonomous optimization platform — `cengine/optimization/` (main, MATURE)

The single most relevant pre-existing asset. Governed closed loop (`controller.py::MetaOptimizer`):

| Concern | Module | Symbol |
|---|---|---|
| Control loop | `controller.py` | `MetaOptimizer` |
| Attribution | `attribution.py` | `PerformanceAttributionEngine` |
| Data-sufficiency gate | `data_sufficiency.py` | `DataSufficiencyController` |
| Hypotheses | `hypotheses.py` | `HypothesisGenerator` |
| Bounded search + solvers | `search.py` | `SearchSpace`, `random_search`, `grid_search`, `successive_halving`, `tpe_suggest` |
| Walk-forward / OOS | `validation.py` | `oos_windows`, `purged_walk_forward` (purged + embargoed, reserves untouched holdout) |
| Economic evaluation + hard gates | `economic.py` | `evaluate_candidate`, `compare_to_baselines`, `EconomicScoreConfig` |
| Persistent memory | `memory.py` | `OptimizationMemory` (append-only JSONL ledger) |
| Champion/challenger | `cengine/learning/orchestration/champion_challenger.py` | `ChampionChallengerHarness` |
| Maturity state machine | `cengine/learning/registry/maturity.py` | `ModelMaturity` (`UNTRAINED→…→SHADOW→PAPER→LIVE`; live = `_APPROVAL_REQUIRED`) |

Objective is a **fixed-formula scalarized economic score with mandatory hard gates** (25% max
drawdown ceiling, `min_sample=30`, no-risk-expansion) that a high return can never buy past.
Accepted candidates are **shadow-eligible only**; the production −0.5% exit is not a tunable
parameter in any search space.

### 1.2 Capital-/equity-dependent runtime components (main)

| Component | Location | Equity input | Kind |
|---|---|---|---|
| `VolatilityScaledQuantityPolicy` | `trade.py:3406-3465` | `account.equity_ticks`, `account.buying_power_ticks` | **Proportional** — `risk_budget = equity × risk_fraction(0.02)`, `qty = risk_budget // ATR_ticks`, capped by `buying_power // price`. Integer shares. |
| `ConfiguredQuantityPolicy` | `trade.py:3986-4003` | none | Fixed `CENGINE_ENTRY_QUANTITY`; not equity-dependent |
| `PortfolioOptimizer` sizing | `cengine/portfolio_optimizer.py:151-241` | `state.account_equity_ticks`, `state.drawdown_fraction` | **Proportional** — `notional = weight × equity`; `allow_fractional` is a *single global flag* (default False), not per-account/per-symbol |
| `PortfolioConstraints.enforce` | `cengine/portfolio_constraints.py:25-162` | equity-relative caps + drawdown | Fractions auto-scale; **drawdown breaker** at 20% is the one genuinely-adaptive (binary) switch |
| `CapitalReservationLedger` | `cengine/capital_reservation.py:56-154` | caller-supplied `base_available_ticks` | Proportional admission control; idempotent by `decision_id` |
| `PortfolioStateBuilder` | `cengine/portfolio_state.py:109-195` | equity high-water, drawdown_bps | Adaptive *input source*, not a sizer |
| Native C++ `RiskEngine` | `risk/risk_engine.cpp:1522-1558`, `risk/risk_engine.hpp:139-195` | `buying_power_ticks` | Authoritative post-sizing gate; `RiskLimits` defaults are **absolute, account-size-agnostic** |

**Verdict:** sizing is **proportional-only** (scales linearly with equity); the *only*
genuinely state-flipping equity adaptation is the binary 20%-drawdown circuit breaker. There
is **no graduated, continuous equity→behavior mapping** — exactly what the directive asks PEAO
to add. There are **no hardcoded account-size tiers / PDT buckets anywhere** (verified: no
`25000`/`pdt`/`account_size`/`tier` trading hits; "tier" only refers to market-data
subscription tiers) — so there is nothing to *remove*, only a continuous layer to *add*.

### 1.3 RL / learning layer — `cengine/learning/` (main, MATURE, recommendation-only)

`LEARNING_PLATFORM_VERSION = learning-platform-1.0.0`. MLX-first with CPU fallback. Hard
invariant: models are **recommendation-only, never submit orders**.

- `offline_rl/` — genuine offline-RL framework: `transitions.py` (`ActionSpace`,
  `TransitionDataset`, `TrainingGuard`, `MANDATORY_EXIT_ACTIONS`), `bc.py` (behaviour
  cloning), `cql_iql.py` (CQL/IQL), `fqe.py` (off-policy evaluation). No IPS/DR (behaviour
  probabilities unknown, never fabricated).
- `environment/replay.py` — `ReplayEnvironment`: deterministic event-driven historical replay
  → labelled offline-RL transitions, protective exit as env dynamics, no future leakage.
- `orchestration/champion_challenger.py` — shadow-only champion/challenger over identical obs.
- `evaluation/economic.py` — `economic_metrics`, `evaluate_returns`, moving/stationary-block
  bootstrap CIs, `DATA_LABEL_REAL/SYNTHETIC`.
- The `rl_reward` search space (turnover/drawdown/tail-risk/concentration penalties) **already
  exists** in `optimization/search.py`.

### 1.4 Portfolio construction (main, MATURE)

`PortfolioOptimizer` (`AllocationPolicy` = MEAN_VARIANCE / RISK_BASED / EQUAL_WEIGHT), CVXPY
`RegimeMarkowitzAllocator`, native C++ `allocate_risk_based`, GPU `metal_portfolio.covariance_from_returns`,
`PortfolioPipeline` (advisory; routes through the existing `CandidateRouter`→RiskEngine→OrderManager
authority, creates no parallel execution engine; default authorization NONE).

### 1.5 Backtest / replay (main, MATURE)

`cengine/alpha/portfolio_replay.py::replay_portfolio` — capital-constrained, cash-conserving,
time-indexed equity curve; `PortfolioReplayConfig.initial_capital` (default 100k),
`allow_fractional_shares`, `cost_frac`, protective/emergency stops, time-stop; `ReplayResult`
emits CAGR/Sharpe/Sortino/maxDD/profit-factor/turnover/capital-utilisation. Plus
`learning/evaluation/economic.py` for CI'd metrics and `cengine/replay.py` for deterministic
journal replay.

### 1.6 Attribution / accounting / journaling (main, MATURE)

- `decision_events.py` (629 lines) — full lifecycle `DecisionEventType` incl. `REALIZED_OUTCOME`
  (`realized_return`, `holding_ns`, `realized_pnl_ticks`), `PORTFOLIO_STATE`,
  `PORTFOLIO_OPTIMIZATION`, `CAPITAL_RESERVATION`, `TRANSACTION_COST_ANALYSIS`;
  `EvidenceProvenance.profitability_claim_allowed` only for `GENUINE_LIVE`.
- `portfolio.py` / `portfolio_state.py` — fixed-point "ticks" `AccountState` / versioned
  `PortfolioState` (equity, cash, buying power, realized/unrealized PnL, high-water, drawdown).
- `metrics.py` — live `portfolio_metrics` telemetry to the journal.
- Persistence: `journal.py` (SHA-256-chained JSONL), `parquet_journal.py` (DuckDB-queryable
  replica — what the gateway reads), `persistence/duckdb_journal.py`.

### 1.7 Per-account isolation (main, PRODUCTION-HARDENED)

`cengine/instance_config.py` resolves `CENGINE_ACCOUNT` → immutable `InstanceConfig`:
account02 uses **only** `*2`-suffixed credentials (zero fallback, fail-closed), a dedicated
namespace (`state/account02/*`, `data/lakehouse/account02`, Mongo `cengine_account02`), never
inherits account01's live endpoint, credentials masked in repr. `trade2.py` is a 9-line shim
(`CENGINE_ACCOUNT=account02` → `import trade`). **One runtime; the accounts diverge only
because sizing reads each account's own equity.** This is the isolation substrate PEAO reuses
verbatim for per-account policy/memory/attribution scoping.

---

## 2. Missing capabilities (the genuine PEAO gaps)

| # | Gap | Evidence | PEAO milestone |
|---|---|---|---|
| G1 | **No equity/BP/fractional-constraint conditioning** in observation, search spaces, or objective | `optimization/search.py` five spaces carry no equity axis | M2, M4, M6 |
| G2 | **No account dimension** in attribution / optimization memory / policy versioning | `attribution.py` slices `symbol_id`/`entry_decision_id` only | M1, M2, M7 |
| G3 | **No time-weighted / cash-flow-adjusted return** anywhere | repo-wide grep `time_weighted\|TWR\|dietz\|IRR\|cashflow\|deposit\|withdrawal` = 0 hits | M1 |
| G4 | **No multi-initial-equity sweep harness** | `replay_portfolio` takes one `initial_capital`; no loop | M3 |
| G5 | **Fractional capability is dead data** — `fractionable` captured (`membership.py:45,118`) but consumed nowhere; `execution.py:258-264` rejects fractional fills | effectively whole-share engine | M1 (diagnosis), M2 (policy), M8 (runtime) |
| G6 | **Absolute, account-size-agnostic floors/caps** — `portfolio_constraints.py:38 min_trade_notional_ticks=1_000`; `risk_engine.hpp:139-168` absolute share/notional/position caps | fixed floors a small account can't clear efficiently | M2, M8 |
| G7 | **No `EquityConditionedPolicy` abstraction** (continuous equity→policy map) | — | M2 |
| G8 | **No partial-fill / min-notional model** in replay (small-account realism) | `portfolio_replay.py:196` all-or-nothing at bar open | M3 |
| G9 | **No equity-conditioned RL observation/reward/action-masking** | `learning/offline_rl/` has no equity feature or feasibility mask | M6 |
| G10 | **CAPOE does not exist as code** — referenced only in reports/planning docs | no `capoe` match in any `.py` on main or any worktree | flag (not a build target unless clarified) |

---

## 3. Integration points (where PEAO attaches — all additive seams)

1. **Sizing/allocation** — the `QuantityPolicy` Protocol (`trade.py:229-239`), injected at the
   composition root (`trade.py:4141-4158`). PEAO's equity-conditioned policy slots in here,
   keyed on verified `AccountIdentity` (`execution.py:32-45`). Portfolio path uses the same arg
   (`trade.py:1603`).
2. **Constraints/optimizer config** — inject a per-account `OptimizerConfig` /
   `PortfolioConstraints` at `trade.py:1604` so `min_trade_notional_ticks`, drawdown, and
   `allow_fractional` become account-specific.
3. **Admission** — `SessionAwareEligibility.extra_checks` via `order_constraints_check` /
   `account_overnight_risk_check` (`execution_eligibility.py:97-110, 215-243`), already wired
   at `trade.py:1599`. The `"fractional_not_permitted"` reason code is the intended seam.
4. **Buying-power budget** — `CapitalReservationLedger.base_available_ticks`
   (`capital_reservation.py:71-93`).
5. **Native risk limits** — push per-account `RiskLimits` into the native engine
   (`risk_engine.hpp:134-195`); *no per-account construction path exists yet — migration M1*.
6. **Fractional capability** — consume `fractionable` (`membership.py:45,118`) in the
   sizing/quantize/execution path (currently dead data).
7. **Optimizer loop** — add PEAO runners + an equity-conditioned search space to
   `MetaOptimizer` (`optimization/controller.py`, `search.py`); reuse `validation.oos_windows`,
   `economic.economic_score`, `OptimizationMemory`.
8. **Multi-objective** — reuse `cengine/pmtde/m4/protocol.py::pareto_frontier` (worktree) and
   CDIA's scalarization; do not write a third.
9. **ATLAS** — the Gen-2 `CanonicalAtlasSeam` (`cengine/pmtde/m9/atlas_bridge.py`, worktree) +
   `qubo.py` classical fallback; `allow_physical=False`, `$0`.
10. **Attribution substrate** — `decision_events.py` + `parquet_journal.py` (`REALIZED_OUTCOME`,
    `PORTFOLIO_STATE`, `portfolio_metrics`) read via DuckDB.
11. **Gateway/dashboard** — new read-only account-scoped endpoints in `opsgateway/app.py`
    (next to `portfolio/history` at `:250`) + source method in `opsgateway/sources.py` +
    pydantic model + TS mirror in `dash/`. **Worktree only, not main.**

---

## 4. Ownership boundaries (authority that PEAO must respect, never assume)

| Authority | Owner | PEAO relationship |
|---|---|---|
| Financial / order admission | native C++ `RiskEngine` (`risk/`) | PEAO is advisory; never submits orders, never relaxes a gate |
| Order submission | `OrderManager` / `AlpacaExecutionVenue` | PEAO never calls it directly |
| Execution eligibility / session gating | `CandidateRouter` + `SessionAwareEligibility` | PEAO adds *checks*, never bypasses |
| Protective −0.5% exit | environment dynamics | never tunable, never a PEAO parameter |
| Live promotion | explicit operator approval (M7 maturity `_APPROVAL_REQUIRED`) | PEAO terminates at `SHADOW` |
| Per-account credentials/namespace | `instance_config.py` | PEAO reads identity; never cross-mixes accounts |
| Durable financial journal | `journal.py` | PEAO writes only its own research ledger, never the order DB |

---

## 5. Data dependencies

- **Genuine closed-position outcomes** (`gold/position_outcomes`): the optimizer's attribution
  is `INSUFFICIENT_DATA` without them. **PEAO-M1 must verify** whether account02's live fills
  have produced enough genuine outcomes to attribute the real divergence — and report
  `INSUFFICIENT_DATA` honestly if not. No fabrication.
- **Capital flows** (deposits/withdrawals) for TWR/Dietz: not currently recorded anywhere (G3).
  PEAO-M1 must source them from the broker account activity feed or mark them unavailable.
- **Point-in-time bars** (`bronze/market_bars`): the replay substrate — present (~6.76M real
  1m bars, AAPL/SPY/QQQ/MSFT/NVDA 2020–2026 per the optimization docs).
- **Per-account lakehouse** (`data/lakehouse/account02`): already namespaced.
- **Execution calibration** (paper vs live slippage/partial-fill/rejection distributions):
  needed for the M3 B/D "live-calibrated" scenarios; if insufficient, label results accordingly.

---

## 6. Performance constraints

- Trading-loop latency baseline (from the regression's perf test): simulated-broker median
  ≈ 2.5 ms, p95 ≈ 2.5 ms (with scanner p95 ≈ 4.7 ms). PEAO policy lookup must stay well under
  this; optimization is **asynchronous and off the trading loop** (directive §10/§11).
- OCI ARM64 host (`cengine-account01/02/runtime/gateway` systemd services) must not be
  saturated by optimization workloads — bounded worker pools, CPU budget, backpressure (M9).
- Native/CPU numerical parity must hold (existing Metal-gating contract).

---

## 7. Required migrations

| Migration | From → To | Milestone |
|---|---|---|
| Per-account `RiskLimits` construction | absolute defaults → account-scoped injected limits | M1/M8 |
| Consume `fractionable` metadata | dead data → sizing/quantize/execution consumer | M2/M8 |
| Equity axis in search/observation/objective | absent → first-class conditioning variable | M2/M4/M6 |
| Attribution + memory keyed by account | symbol/signal only → + `account_id` | M1/M2 |
| TWR/Dietz return layer | none → on top of `PortfolioState` snapshot stream | M1 |
| Multi-equity sweep | single `initial_capital` → parameter grid + A/B/C/D controls | M3 |
| Branch integration | optimizer(main) + pareto/ATLAS(pmtde worktree) + RL-250M(rl worktree) | decision before M5/M6 |

---

## 8. Must-not-change (invariants PEAO preserves)

1. The **1908-test baseline** stays green at every milestone boundary.
2. Native C++ `RiskEngine` remains the **sole financial authority**; PEAO submits no orders.
3. The production **−0.5% protective exit** is untouched and non-tunable.
4. **Per-account isolation** (`instance_config.py`) is never weakened; no account consumes
   another's policy/capital/state.
5. **No live promotion** without the established M7 certification + explicit operator approval;
   PEAO defaults to **shadow mode**, gated by feature flags per account.
6. **No fabricated** data/outcomes/returns/broker-responses/certification evidence;
   `INSUFFICIENT_DATA` is a first-class, honest result.
7. The gateway stays **read-only, lease-free, off the trading critical path**.
8. ATLAS stays `allow_physical=False`, **$0** (zero-cost provider), order-incapable.

---

## 9. Baseline regression status (directive §3 requirement)

Captured before any PEAO modification — `reports/peao/m0_baseline_regression.json`:

```
branch main @ 3274bca · pyenv 3.11.8
python -m pytest -q -x
1908 passed, 1 skipped, 0 failed  (100.05s, exit 0)
```

Recovery tag: **`pre-peao-m0-baseline@3274bca`**. PEAO work proceeds on **`feature/peao`**.

---

## 10. Decided build plan (offline-achievable core first, per directive §15 priority)

PEAO is implemented as a new **strictly-additive** package `cengine/peao/`, default-OFF,
shadow-only, reusing the inventory above. Prioritised order (M0–M4 + runtime first):

- **M1** — account-aware performance attribution: TWR / modified-Dietz / cash-flow-adjusted
  growth (G3), factor decomposition of the account01-vs-account02 divergence, whole-share /
  min-notional / fractional counterfactuals (G5/G6). Honest `INSUFFICIENT_DATA` where genuine
  data is absent (§5).
- **M2** — `EquityConditionedPolicy`: per-account versioned policy with a *continuous*
  equity→parameter mapping, constrained inside existing mandatory risk limits (G1/G6/G7).
- **M3** — multi-equity simulation lab: wrap `replay_portfolio` in an equity grid + add
  partial-fill/min-notional realism (G4/G8) + the mandatory A/B/C/D controlled experiment.
- **M4** — multi-objective optimization: equity-conditioned objective extending `economic.py`,
  reusing `pareto_frontier` and the deterministic-baseline-first discipline (G1).
- **M5 ATLAS / M6 RL / M10 GLACIAL** — integrate where unblocked, otherwise honestly mark the
  external blocker (worktree branch integration, ATLAS service, dashboard-not-on-main).
- **M7–M9, M11** — lifecycle, runtime governance, OCI/native performance, consolidated
  certification — layered on the above with the same shadow-only, risk-authoritative discipline.

No implementation claim exceeds its evidence; a negative optimization result is a valid result.
