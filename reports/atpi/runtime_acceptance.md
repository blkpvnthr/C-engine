# ATPI (M9.11) — Runtime Integration Acceptance

Branch `feature/m9-adaptive-temporal-pattern-intelligence`. All results from genuine data/tests on
Apple M5 Max (Python 3.11.8, MLX/Metal). ATPI remains **shadow-only**: no order/broker/risk surface,
native RiskEngine + −0.5% protective exit + 5-second backstop + centralized OrderManager untouched,
live-capital disabled, frozen gates `22136c42daa0c109` unchanged, NO_TRADE the preferred policy.

## 1. What was integrated (requirement → location)
`python trade.py` (MarketEngine) now auto-orchestrates ATPI as **detached, shadow-only** tasks — the
exact `_learning`/`_lakehouse` idiom (env-gated, try/except, excluded from the `FIRST_COMPLETED` wait
set, heavy work in a thread executor). **Zero hot-path change** (no edit to `_publish_market_event`,
OrderManager, CandidateRouter, RiskEngine, or ProtectiveExitCoordinator).

| Requirement (§1) | Implementation |
|---|---|
| Real-time temporal inference + pattern detection + prediction journaling | `MarketEngine._run_atpi_shadow` → `ATPIRuntimeService.run_once` (lazy model load, 5-min cadence, immutable journal) |
| Model artifact discovery + validation | `MarketEngine._build_atpi_service` / `ContinuousATPIService.validate_artifacts` (reload + checksum) |
| Initial training when absent / evidence-driven retrain / backtest / walk-forward / OOS / select | `ContinuousATPIService.run_once` → `tools/atpi_research.py` as an **isolated subprocess**, OFF-session only, opt-in `CENGINE_ATPI_RESEARCH_TRAINING=1` |
| Historical acquisition + incremental recovery | existing `ContinuousWarmupScheduler` + checkpoints (reused) |
| Drift monitoring / autonomous research scheduling | off-session `_run_atpi_research` loop, calendar-gated (`is_regular_session`) |
| Forward outcome maturation / post-session eval | immutable journal (`data/lakehouse/atpi_predictions.jsonl`) + §60 re-score |
| Dashboard observability | `_atpi_dashboard_stats()` added to the engine dashboard |

The off-session service is also exported for the separate `python -m cengine.runtime` supervisor
(`ContinuousATPIService`).

## 2. Integrated startup verification (executed)
- **Import/composition:** `import trade` clean; all ATPI hooks present.
- **`python trade.py --validate` → RESULT: READY** (native module, scanner, deps, universe, scan config, creds).
- **`python trade.py --status` → rc 0** (read-only; PAPER account equity $10,051.88, 6 open positions).
- **Cold startup:** model reloaded from registry (`atpi_5Min_h12_w20_s48-1796084384`) + inference on genuine SPY 5Min in **1.59 s** → `cold_startup_validation.json` PASS.
- **Warm startup:** second load, version-consistent → `warm_startup_validation.json` PASS.
- **Recovery:** historical-ingestion + warm-up checkpoints present; `ArtifactStore.recover_incomplete()` cleans interrupted writes; content-hashed idempotent artifacts/ingestion; append-only journal → `recovery_validation.json` PASS.
- **Session transitions:** `is_regular_session` / `next_transition` verified; off-session research gate confirmed → `session_transition_validation.json` PASS.
- **Workload isolation:** detached tasks excluded from `FIRST_COMPLETED`; executor-backed; per-symbol fail-isolation; GPU-admission ladder present; no order/broker surface → `workload_isolation_validation.json` PASS.
- **Full regression (M1–M9 + ATPI + M9.11):** **1,147 tests pass**, 0 failures (after the `trade.py` edits).

## 3. December 1 live-data shadow session
- **Bounded verified run** of the standalone read-only session runner (`tools/atpi_shadow_session.py`): 40 symbols, **40 predictions journaled**, 0 errors, **0 orders**. All STALE — correct, because the run was **pre-market (08:11 ET)** so the freshest loadable 5Min bar is stale; dispositions become fresh once live bars flow after 09:30 and are resampled from the lakehouse.
- **Precise limitation (§8):** a production engine is **already running** — `trade.py --enforce-exits` (PID 48850, since Saturday), live on the PAPER account with **6 open positions** it is actively protecting. Starting a second full `trade.py` would put **two engines reconciling/routing on the same account** — violating the single-OrderManager / single-authority invariant. I did **not** kill or restart the running protective-exit engine (a live, risk-bearing operator process). Therefore:
  - **In-engine ATPI** (auto-run by `python trade.py`) is fully integrated and verified, and activates on the next clean engine start — an **operator decision** to restart the production instance on this branch's code.
  - **For today, without disrupting the running engine:** run the **standalone read-only** `tools/atpi_shadow_session.py --until-close`. It consumes the live bars the running engine writes to the shared lakehouse and journals genuine forward predictions, with **no broker, no orders, no account reconciliation** — safe alongside PID 48850.
- **Performance note:** `load_bars_fresh` does a per-symbol DuckDB glob scan (~1 s/symbol); the shadow cadence is therefore set to **5 minutes** (matching the 5Min horizon). A future optimization is a single batched scan for all shadow symbols.

## 4. Safety invariants (preserved + verified)
Native C++ RiskEngine sole authority; mandatory −0.5% protective exit + 5-second backstop independent and unchanged; centralized OrderManager sole broker path; ATPI has **no** order/broker/risk surface (verified by test); ATPI failures fail closed and cannot delay protection; live-capital disabled; frozen gates unchanged; NO_TRADE preferred (no arm passed the gates).

## 5. Acceptance classification
- **Engineering integration:** `ENGINEERING_VALIDATED` — ATPI wired into `trade.py`, verified, 1,147 tests green.
- **Operational:** `LIVE_DATA_SHADOW_READY` — auto-runs on `python trade.py`; standalone session available today.
- **Economic:** `NOT_CERTIFIED` (unchanged) — cash/NO_TRADE preferred.
- **Capital deployment:** `NOT_AUTHORIZED`.
- **Remaining limitation:** activating the in-engine shadow session requires restarting the already-running production engine (operator decision); a safe read-only standalone session is provided and bounded-verified.

Evidence: `trade_runtime_integration.json`, `automatic_{training,backtesting,oos}_validation.json`,
`cold_startup_validation.json`, `warm_startup_validation.json`, `recovery_validation.json`,
`session_transition_validation.json`, `workload_isolation_validation.json`,
`forward_session_configuration.json`. Reproduce: `python tools/atpi_runtime_acceptance.py`;
`python trade.py --validate`; `python tools/atpi_shadow_session.py --duration-s 75`.
