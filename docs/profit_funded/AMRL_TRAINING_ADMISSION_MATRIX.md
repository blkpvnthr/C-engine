# AMRL Training-Admission Matrix (§2)

Per directive §2: identify every outstanding RL-training-admission requirement, its implementation
location, verification evidence, and status — not merely "closed". Economic training opens only when
the applicable gates are **independently satisfied**. Smoke tests (synthetic env rollouts) are
engineering validation, **not** economic evidence.

Status: DONE (verified) · PARTIAL (works, gaps noted) · BLOCKED (external) · NOT_STARTED.

| # | Requirement | Location | Status | Evidence / remaining |
|---|-------------|----------|--------|----------------------|
| 1 | Exact native fractional risk | `risk/risk_engine.{hpp,cpp}`, `native_adapters.py` | DONE | 13+400 differential tests; buy-ceil; conflict-reject |
| 2 | Persistent fractional reservations | `cengine/reservations.py` | DONE | 9 tests (oversell, partial-fill, concurrency) |
| 3 | Atomic risk-check→reserve | `native_adapters.py` (locked evaluate) | PARTIAL | RLock per adapter; single-account TOCTOU covered; cross-process not modeled |
| 4 | Shared/persistent account state across orders | `simulation/kernel.py` | DONE | persistent kernel; not fresh-per-order; 11 tests |
| 5 | Minute-level (M5) event-driven simulation | `kernel.py` + `data.load_intraday_bars` | DONE | genuine M5 (10k+ bars/sym), no same-bar look-ahead |
| 6 | Realistic execution (market/limit/stop, partial, slippage) | `kernel._try_fill` | PARTIAL | market/limit/stop + partial + slippage + conservative fills; **no latency / liquidity-cap / market-impact model** |
| 7 | Settlement | `kernel` (T+N unsettled→settled) | PARTIAL | counts in BARS; **§4 wants settlement-in-SESSIONS + account-type rules** |
| 8 | Corporate-action integration | `kernel.run(corporate_actions=)` | PARTIAL | splits/dividends on ledger (3 tests); **pending-order split-adjustment NOT done**; split-adjusted-price vs explicit-event double-adjust needs end-to-end check |
| 9 | Exchange-calendar sessions | `data` resampling only | NOT_STARTED | M5 bins are session-safe, but **no explicit calendar (holidays/early-close/DST) object**; kernel has no session boundaries |
| 10 | Protective-order execution | `kernel` sell-stop + `pbm_execution` | DONE | 3 stop tests + protective-stop-on-crash |
| 11 | Dependent replacement orders | — | NOT_STARTED | REPLACE frees capital; atomic dependent re-entry not implemented |
| 12 | Portfolio-wide risk constraints | PEAO concurrency + native exposure | PARTIAL | concurrency cap + per-order native exposure; **covariance/sector/ES (PF9.1) NOT complete** |
| 13 | Deterministic restart/recovery | `kernel` deterministic replay | PARTIAL | deterministic replay verified; **checkpoint/resume-from-mid-episode NOT implemented** |
| 14 | Operating-mode parity (sim/replay/paper/live-prep) | shadow seam `shadow_sink.py` | NOT_STARTED | production shadow seam exists (default-off); **parity harness NOT built** |
| 15 | Canonical equity accounting | `PositionLedger` + `EquityRecorder` | DONE | conservation invariants; exposure-aware metrics |
| 16 | Verified performance metrics | `backtesting/reporting/metrics.py` | DONE | fixture-validated; feeds certification gates |
| 17 | Deterministic strategy parity (PBM/STV refs) | `strategies/*` | DONE | faithful reference tests |
| 18 | Baselines available (B0–B7, deterministic) | `baselines.py`, `kernel_comparison.py` | DONE | 14 tests + genuine comparison |
| 19 | Causal features (no leakage) | `signals.py`, `pin_bar_magic.py` | DONE | causal-by-construction; no same-bar look-ahead |
| 20 | Reproducible dataset partitions | `research/refinement._split3` + `dataset_hash` | DONE | 3-way train/val/PROTECTED; content hash |
| 21 | Trading RL environment | `rl/trading_env.py` | DONE (scaffold) | gym-style, kernel-backed, 6 smoke tests (engineering only) |

## Verdict

Trading RL **economic** admission remains **CLOSED**. The specific remaining blockers are the
PARTIAL/NOT_STARTED rows: **§9 exchange calendar, §7 settlement-in-sessions, §8 pending-order
corporate-action adjustment, §11 dependent replacement orders, §13 checkpoint restart, §14
operating-mode parity harness, §12 PF9.1 portfolio risk, §6 latency/liquidity execution realism.**

The environment and all RL scaffolding are built and smoke-tested so that behavioral cloning /
offline-RL can begin the moment these gates close — but no economically meaningful training runs
until they do, and no smoke-test result is presented as economic evidence.

## Nearest-term critical path to open admission
1. Exchange-calendar object + session boundaries in the kernel (§9) → enables §7 settlement-in-
   sessions.
2. Operating-mode parity harness (§14) over historical/replay.
3. Pending-order corporate-action adjustment + double-adjust audit (§8).
Then: behavioral cloning from the deterministic PBM/lifecycle policies as the first learned step.
