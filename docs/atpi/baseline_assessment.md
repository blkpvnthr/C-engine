# ATPI (M9) — Baseline & Research-Integrity Assessment (M9.0)

**Branch:** `feature/m9-adaptive-temporal-pattern-intelligence`
**Starting commit:** `6151de6` — *fix(session): gate order routing on the NYSE holiday + early-close calendar*
**As-of:** 2026-11-30
**Machine-readable evidence:** `reports/atpi/{baseline_audit,data_integrity_audit,holdout_inventory}.json` (regenerate: `python tools/atpi_baseline_audit.py`)

This is the mandatory preliminary assessment (directive §2 / §5). It establishes ground truth from the **actual** repository — not the directive's assumed names — before any ATPI implementation. Nothing here is fabricated; cited figures are labelled against their source.

---

## 1. Environment (verified)

| Item | State |
|---|---|
| Python | 3.11.8 (`.venv`) on Apple Silicon (M5 Max class) |
| MLX / MLX-Metal | **present and importable** → GPU training feasible |
| Native extension | `_cengine_native` **loads** (`build-metal/_cengine_native.cpython-311-darwin.so`) |
| `import cengine` | clean (rc=0) |
| Core deps | numpy 2.4.6, pandas 3.1.1, pyarrow 26.0.1, duckdb 2.0.1, scikit-learn 1.9.1, scipy 1.17.1, h5py 3.16.0, alpaca 0.45.0 |
| Alpaca creds | `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` / `CENGINE_ALPACA_FEED` present in `.env` |

**Conclusion:** the environment supports genuine GPU training, backtesting and lakehouse I/O locally. No environment blocker.

---

## 2. Genuine historical corpus (re-verified fresh)

`data/lakehouse/bronze/market_bars/` — genuine SIP bars, feed-partitioned, OHLC/point-in-time clean:

| Family | Bars | Symbols | Span |
|---|---|---|---|
| 1Min (self-describing) | 6,764,426 | 5 (AAPL, MSFT, NVDA, SPY, QQQ) | 2020-01-01 → 2026-11-21 |
| 5Min (self-describing) | 5,453,165 | 31 | 2020-01-01 → 2026-11-21 |
| New live-engine (no `timeframe` col) | 2,289 | 54 | 2026-11-23 → 2026-11-27 |
| **Total** | **12,219,880** | 60 symbol_ids | 2020-01-01 → 2026-11-27 (1803 trading days) |

Fresh integrity checks (whole corpus, this run): **0** OHLC-ordering/positivity/volume violations; **0** look-ahead/null-availability bars; uniform `price_scale = 10000`. Consistent with the M7 certification (`reports/certification/data_integrity.json`: 12.2M bars, 0 dup, ≥90% session coverage, 1m→5m alignment 99.99%).

**L1 microstructure:** only ~3 days of genuine SIP quotes/trades on disk (2026-11-23…25). ATPI-12 (microstructure fusion) therefore stays **`INSUFFICIENT_DATA`** for economic claims (matches the M8 finding); the collection/persistence infrastructure is built and tomorrow's session accumulates forward evidence.

---

## 3. Findings requiring action

### 3.1 `htf_trend` provenance (directive §5 — explicitly flagged)
`cengine/alpha/features.py:95-99` defines `htf_trend_15/60 = sign(c − c_lag{15,60})`. These are **trailing n-bar spaced-close sign changes** on the 1-minute series. They are correctly **look-ahead-free** and never use a developing candle, **but they are not exchange-session-aligned higher-timeframe candles** (a trailing 15-bar window equals a session 15-min candle only at exact boundaries). The docstring's "completed-candle safe" means *no developing candle*, not *session-aligned*.
→ **Disposition:** preserve as trailing-return features; M9.2 `aligned_bars.py` adds genuinely session-aligned completed-candle features **separately** using the NYSE calendar (`cengine/runtime/calendar.py`).

### 3.2 Schema evolution (directive §5 — "schema evolution")
Partitions written ≥ 2026-11-23 by the live engine use a **different** bar schema: they drop `timeframe`/`schema_version`/`feed` and add `receipt_timestamp_ns`/`sequence`.
→ **Disposition:** canonical timeframe normalisation from source provenance + a backward-compatible reader + **quarantine** for ambiguous records (do **not** blindly assume 1Min). Regression tests cover both old and new partitions. (Task tracked separately.)

### 3.3 Consumed holdouts (directive §26/§50 — hard firewall)
All **31** historical symbols are already consumed: the 5 core (M7 sealed holdout + M8 development, 1Min) and the 26-instrument confirmatory cohort (M8 §26, 5Min). Per §26 these are **permanently consumed** and cannot serve as untouched independent evidence for M9.
→ **Consequence:** a genuine independent-certification test (**Gate G**) requires **never-used** symbols. Authorized acquisition (below) provides them; until a sealed cohort satisfies the registered independence + quality rules, **Gate G = DEFERRED**.

---

## 4. Reuse map (directive §35 — extend, do not duplicate)

Nearly all ATPI machinery already exists and will be **extended**:

- **Features / fill / excursions:** `alpha/features.py`, `alpha/portfolio_replay.py` (`resolve_exit`, `replay_portfolio`, `ReplayResult`), `alpha/failure_attribution.py` (MAE/MFE).
- **Lakehouse:** `lakehouse/{bronze,silver,gold,feature_store,config,historical}.py` (ASOF point-in-time join; bounded resumable ingestion).
- **Learning:** `learning/supervised/mlx_models.py` `_MLXBase` (reusable MLX/Metal training loop — subclass, swap `_MLP` for a temporal net); `learning/registry` `ModelCard`; `learning/inference` (abstention-capable serving).
- **Optimization / OOS:** `optimization/{experiments,memory,search,validation}.py` (TPE, successive-halving, **`purged_walk_forward` + embargo exist**).
- **Certification:** `certification/holdout.py` (`HoldoutSeal`), `certification/gates.py` (`FrozenEconomicGates`, fingerprint **`22136c42daa0c109`** — not to be modified).
- **Regime / cost / parity:** `regime_engine.py` (PIT + hysteresis), `transaction_cost.py`, `metal_validation.py` + `metal_cpu_ref.py`.
- **Entry point:** `trade.py` (sole operational entry; `run.py`/`start_engine.py` were deleted — do not restore).

**Gaps ATPI actually builds:** candlestick-pattern geometry; multiscale temporal tensors + session-aligned bars; ATPI gold datasets with path/barrier labels; a temporal encoder net; distributional/barrier/survival heads; shadow-inference wiring + prediction journaling.

---

## 5. Preserved M8 negative findings (not to be overwritten)

Per-trade expectancy **−0.00108**, profit factor **0.64**, portfolio Sharpe **−5.2**, capital-constrained max drawdown **80.3%**, MAE **−0.69%** vs MFE **+0.58%** (adverse exceeds the −0.5% stop ⇒ entry-quality problem), −0.5% stop recovers above exit within 60 min **95.7%** but above entry only **47.7%**, cash dominates active (**+0% vs −80%**), autonomous lifecycle accepted **0** / rejected **6** / deferred **2**, fresh-26 corroboration expectancy **−0.001** / PF **0.67**. **Conclusion: no deployable edge; even negative at zero cost.** ATPI must independently reproduce and must not manufacture a contradicting result.

---

## 6. Feasibility verdict by acceptance gate

| Gate | Verdict | Basis |
|---|---|---|
| A Mathematical correctness | **ACHIEVABLE** | pure deterministic math, CPU-ref + property tests |
| B Research data integrity | **ACHIEVABLE** | corpus clean; firewall + schema fix in place |
| C Computational correctness | **ACHIEVABLE** | MLX + native load; parity template exists |
| D Learning validity | **ACHIEVABLE** | registry/artifacts/maturity reused |
| E Statistical evidence | **ACHIEVABLE (dev/walk-forward)** | purged WF across 2020–2026 regimes |
| F Economic evidence | **LIKELY NEGATIVE / INCONCLUSIVE** | strong prior M8 negative evidence; frozen gates unchanged |
| G Independent certification | **DEFERRED → conditional** | needs sealed fresh cohort from authorized acquisition |
| H Operational isolation | **ACHIEVABLE** | shadow-only; native protection untouched |

---

## 7. Authorization & data-role firewall (user, 2026-11-30)

Authorized to acquire genuine historical SIP data under the **existing** Algo Trader Plus subscription (progressive 100→1000 symbols, diverse, 2020→now), **concurrent** with implementation, no new paid services, no further approval. Before processing, register data roles: `development / validation / calibration / instrument_generalization / sealed_independent_certification`, reserve unaccessed chronological periods, and track every access via `HoldoutSeal` (audit must show 0 double-touch). Frozen gate fingerprint **`22136c42daa0c109`** preserved. Live-capital trading remains disabled; mandatory −0.5% protection and native RiskEngine authority untouched.

**Dec-1 target:** `ENGINEERING_VALIDATED + TRAINED + BACKTEST_EXECUTED + OOS_EVALUATED + LIVE_DATA_SHADOW_READY`. Economic/independent certification reflect actual results, not deadline pressure.
