# C-Engine — Master Execution Ledger & Acceptance Matrix

Persistent per §3/§27. Statuses: NOT_STARTED · IN_PROGRESS · IMPLEMENTED · COMPONENT_VERIFIED ·
INTEGRATION_VERIFIED · RESEARCH_VALIDATED · ECONOMICALLY_VALIDATED · BLOCKED · FALSIFIED.
Baseline: `pf-fractional-reservations-local`, 2,339 tests green. Branch `feature/peao` (local).

> Honesty rule (§3): component tests passing ≠ specification complete. No economic/production claim
> is made from implementation completion. Distinguish implemented / research-validated / economically
> validated / paper-validated / live-authorized.

## Specification matrix (major areas)

| Spec | Status | Evidence / files | Remaining |
|------|--------|------------------|-----------|
| PF0–PF7 lifecycle (ledger, lifecycle SM, tester, CTE, scale/harvest/reload/protect) | COMPONENT_VERIFIED | `cengine/profit_funded/*`, `tests/profit_funded/*` | exercise in persistent kernel |
| PF8 Bayesian admission gate (research-only) | COMPONENT_VERIFIED | `bayesian.py`, `forecast_validation.py` | PF8.1 real-data admission (Track B) |
| PF8.1 statistical intelligence | NOT_STARTED | — | Track B: multi-TF features, forecasts, admission |
| PF9 portfolio evaluation | COMPONENT_VERIFIED | `portfolio_evaluation.py` | PF9.1 covariance/sector/ES + joint selection |
| PF9.1 portfolio-wide optimization | IN_PROGRESS | capital-state done (`a8791ba`) | covariance/sector/ES/joint (Track C) |
| OPT1 snapshot CTE | COMPONENT_VERIFIED | `snapshot.py`, 47× speedup | — |
| UnifiedLifecyclePolicy (PF1–PF7 orchestration) | COMPONENT_VERIFIED | `lifecycle_policy.py`, 12 transition fixtures | run in persistent kernel |
| §3 missing-action diagnostics | COMPONENT_VERIFIED | `ActionAvailability`, genuine distribution | — |
| §2 PEAO lifecycle conditioning | COMPONENT_VERIFIED | `lifecycle_policy.py` peao_policy | portfolio-wide (Track C) |
| Native fractional risk contract | COMPONENT_VERIFIED | `risk/risk_engine.*`, 13 tests, 400 differential | Linux ARM64 + benchmarks |
| Native contract §3 audit (conflict-reject, buy-ceil) | COMPONENT_VERIFIED | `risk_engine.cpp` | — |
| Fractional reservations | COMPONENT_VERIFIED | `cengine/reservations.py`, 9 tests | restart recovery, broker reconcile, OOO events (§4) |
| NativeRiskAdapter/SimulatedRiskGate fractional wiring | COMPONENT_VERIFIED | `native_adapters.py`, `risk_gate.py` | TOCTOU audit, persistent-state integration |
| Minute-level event-driven kernel | COMPONENT_VERIFIED | `simulation/kernel.py` (8 tests), `kernel_lifecycle.py` (2 tests) | corporate-action events, stop orders, dependent-replacement, exchange-calendar sessions, genuine-minute-data run |
| Lifecycle episode runner (daily) | COMPONENT_VERIFIED | `simulation/lifecycle_episode.py` | superseded by persistent kernel |
| Baseline signal provider (research-only) | COMPONENT_VERIFIED | `simulation/signals.py` | replace w/ admitted PF8.1 |
| B0–B7 comparative baselines + harness | COMPONENT_VERIFIED | `baselines.py`, `comparison.py`, 14 tests | B8 (admission), B9 (RL); ablations |
| Account tear sheets (metrics/equity/charts) | COMPONENT_VERIFIED | `backtesting/reporting/*` | heatmap/rolling/PDF (Track D) |
| Campaign candlestick tear sheets | COMPONENT_VERIFIED | `campaign_report.py` | overlays (theo-avg/break-even/trailing) |
| Capital-utilization analytics | COMPONENT_VERIFIED | `reporting/utilization.py` | — |
| ReportLab PDF rendering | NOT_STARTED | weasyprint blocked | Track D |
| Historical data catalog + provenance | IN_PROGRESS | `backtesting/data.py`, §11 NVDA clean | full calendar/sessions/corp-action cert (Track A §6) |
| PF12 economic qualification | NOT_STARTED | — | after fidelity gates (Track E) |
| PF11 RL | NOT_STARTED | offline RL infra exists `cengine/learning/` | env after prerequisites (Track F) |
| PF13 STRIX | BLOCKED | separate repo `/Users/blkpvnthr/STRIX` unreachable | local contracts only |
| PF14 GLACIAL | IN_PROGRESS (separate repos) | prior M7 merged | Strategy Lab backend contracts |
| PF15 paper validation | NOT_STARTED | — | gates + monitors (no activation) |
| PF16 production readiness | NOT_STARTED | OCI deploy prior work | artifacts only (no deploy) |
| Production shadow seam (PositionLedger) | COMPONENT_VERIFIED | `shadow_sink.py` (default-off) | operating-mode parity harness (§17) |

## AMRL program (SuperTrend primary foundation)

| Milestone | Status | Evidence |
|-----------|--------|----------|
| AMRL-M00 infrastructure audit | COMPONENT_VERIFIED | recon: no SuperTrend/RSI existed; `sma` (indicators.py), `ATRTracker` (trade.py), Strategy framework (strategies.py) reusable |
| AMRL-M01 contracts / STV hierarchy | COMPONENT_VERIFIED | `docs/strategies/STV_HIERARCHY.md`, immutable Pine `STV_SUPERTREND_PINE_REFERENCE.pine` |
| AMRL-M02 STV-001 deterministic reference | COMPONENT_VERIFIED | `cengine/profit_funded/strategies/stv_supertrend.py` (SuperTrend+Wilder RSI+policy), 8 tests; genuine daily: 4–8 flip+whale entries/symbol/780 bars |
| STV-002 equity-conditioned | NOT_STARTED | — |
| STV-003 profit-funded adaptive (SuperTrend→UnifiedLifecyclePolicy confidence) | COMPONENT_VERIFIED | `strategies/stv_lifecycle.py` make_stv003_decider; 2 tests; genuine $821→6 fills/$931.83, $10k→9 fills/$10,523.67 (native-gated; no economic claim) |
| STV-004 Bayesian / STV-005 Meta-RL | NOT_STARTED | gated on PF8.1 admission / PF11 |
| AMRL-M06 certified RL env (Gymnasium) | NOT_STARTED | gated on §33 admission (kernel validated) |

## PBM program (Pin Bar Magic — NEW primary foundation; SuperTrend/STV = challenger/feature)

| Milestone | Status | Evidence |
|-----------|--------|----------|
| PBM-M00 immutable Pine | COMPONENT_VERIFIED | `docs/strategies/PBM_PIN_BAR_MAGIC_PINE_REFERENCE.pine` |
| PBM-M01 faithful reference | COMPONENT_VERIFIED | `strategies/pin_bar_magic.py` PBM001Reference (EMA/WilderATR/pin-bar/fan/pierce), 9 tests |
| PBM-M02 corrected long-only | COMPONENT_VERIFIED | PBM002LongOnly (entry=qualifying pin-bar high, real stop, strictly long-only); genuine daily 10–16 signals/symbol/780 bars |
| PBM-M03 stop-entry + protective-order integration | COMPONENT_VERIFIED | kernel `order_type='stop'` + stop_ticks (3 tests) + `strategies/pbm_execution.py` make_pbm_stop_entry_decider (buy-stop@qualifying-high + risk-sized + cancel + protective sell-stop + recross exit, 4 tests). Genuine native-gated runs end-to-end (no economic claim) |
| PBM-M04 profit-funded lifecycle (PBM→UnifiedLifecyclePolicy over kernel) | COMPONENT_VERIFIED | `strategies/pbm_lifecycle.py` make_pbm004_decider; 3 tests; genuine $821→6 fills/$960.87, $10k→10 fills/$10,474.32 (native-gated; no economic claim) |
| PBM-003 PEAO equity-conditioned | COMPONENT_VERIFIED | `make_pbm004_decider(peao_policy=...)` conditions entry threshold/sizing/exposure-cap + enforces concurrency cap; test holds ≤1 position under a 1-position policy |
| Kernel-decider comparison harness | COMPONENT_VERIFIED | `simulation/kernel_comparison.py` run_kernel_comparison + standard_decider_set (B0-B7/STV-003/PBM-004/PBM-stop over the same kernel); 3 tests; genuine $10k table emitted (comparative only) |
| PBM-M05..M14 | NOT_STARTED | fan/pierce intelligence, Bayesian, multi-TF, Meta-RL, autonomous refinement |

## M5 primary-timeframe amendment

| Item | Status | Evidence |
|------|--------|----------|
| Comparison audit (§2) | COMPONENT_VERIFIED | `docs/strategies/PBM_COMPARISON_AUDIT.md` — initial table = exposure/unclosed-position artifact, not skill |
| Comparison analytics (§3) | COMPONENT_VERIFIED | KernelResult + table: realized/unrealized, open/closed campaigns, deployed fraction, buys/sells |
| Kernel corporate actions | COMPONENT_VERIFIED | `kernel.run(corporate_actions=…)` splits/dividends; 3 tests |
| M5 session-aware data path | COMPONENT_VERIFIED | `data.load_intraday_bars`/`load_aligned_intraday`; M5 primary (H1 = reference/compare); PBM-004 runs on genuine M5 (10,116 bars/sym); 4 tests |
| M5 strategy qualification | NOT_STARTED | needs exposure-matched eval + signal retune at M5 resolution |
| Autonomous refinement loop (AMRL-M31/M32/M35-M38) | COMPONENT_VERIFIED | `research/strategy_genome.py` + `research/refinement.py` (deterministic champion-challenger, walk-forward train/eval, genealogy, modification reports, negatives preserved); 6 tests |
| First genuine M5 refinement run | RESEARCH_VALIDATED (negative) | AAPL/MSFT Q1-2024 M5 (10,255 bars/sym), 3 iters → NO_CANDIDATE each; champion retained. Honest negative |
| §2 experiment dedup + §4 protected partitions | COMPONENT_VERIFIED | `research/experiment_registry.py` (condition-aware dedup, dataset_hash, full metadata) + refinement EXHAUSTED/early-stop + 3-way train/validation/PROTECTED split (protected never consulted); 8 tests. Fixes the redundant-iteration audit finding |
| §4 adaptive exploration controllers + §5 multi-param genome | COMPONENT_VERIFIED | `research/controllers.py` CoordinateSearch + seeded RandomSearch over a common `propose` interface (valid+unseen only); genome.mutate (multi-param) + is_valid (fan-order); 12 tests. Genuine M5 comparison: coordinate 8 exp / random 21 exp, both retain baseline (honest negative). Baselines for the learned research controller |

| §3 effective-config dedup audit | COMPONENT_VERIFIED | genome config_hash from COMPILED config; distinct proposals→same executable dedup; test |
| §9 trading RL environment | COMPONENT_VERIFIED (scaffold) | `rl/trading_env.py` gym-style over the kernel (shared `_process_bar`); long-only actions, masks, log-equity reward, deterministic; 6 smoke tests (engineering, NOT economic) |
| §2 training-admission matrix | COMPONENT_VERIFIED | `AMRL_TRAINING_ADMISSION_MATRIX.md` — 21 reqs; economic admission CLOSED; remaining: calendar/session-settlement/corp-action-pending/dependent-replace/checkpoint/parity-harness/PF9.1/latency |

| §13 demonstration pipeline + deterministic teacher | COMPONENT_VERIFIED | `rl/demonstrations.py` (pbm_like_teacher → TradingEnv demos: obs/mask/action/reward; incl losing/abstention) |
| §14 behavioral cloning (first learned policy) | COMPONENT_VERIFIED (engineering) | `rl/behavioral_cloning.py` pure-numpy masked multinomial-logistic; ≥90% teacher-imitation, 100% mask compliance, deterministic; 4 tests. NOT economic (admission closed; synthetic demos) |

## Execution ledger (live)

- **Current milestone:** Track A persistent kernel DELIVERED (SimulationClock loop / resting-order
  lifecycle / conservative FillEngine / T+N settlement / fractional reservations / native-risk per
  order / no same-bar look-ahead / deterministic replay / UnifiedLifecyclePolicy runs over it).
- **Just completed:** master ledger; persistent kernel `simulation/kernel.py` + `kernel_lifecycle.py`.
- **Active tracks next:** A remainder (corp-action events, stop orders, genuine-minute-data run),
  then B (PF8.1 features), C (PF9.1), D (reporting/PDF).
- **Recovery tags (local):** pre-native-fractional-local, pf-native-fractional-and-baselines-local,
  pf-native-fractional-wired-local, pf-fractional-reservations-local, pf-persistent-kernel-local.
- **Known external blockers:** STRIX repo unreachable; GLACIAL separate repos; OCI deploy gated;
  no options/fundamental/news feeds; paid/quantum services forbidden (zero-cost policy).
- **Next executable tasks:** (1) corporate-action events + exchange-calendar sessions in the kernel;
  (2) genuine minute-data kernel run ($821/$10k) producing tear sheets; (3) Track B multi-TF causal
  feature scaffolding + statistical baselines; (4) Track D account-tearsheet heatmap/rolling + PDF.

## Guardrails (never violate)
Long-only; exact fixed-point; native RiskEngine sole authority; account isolation; deterministic
replay; no end-of-day forced liquidation; no production deploy / live activation; preserve negatives;
no fabricated performance; theoretical-average is accounting/decision state, not a reward objective.
