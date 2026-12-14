# PF ↔ C-Engine Infrastructure Integration Audit

Mandated reconciliation of the new profit-funded (PF) / backtesting components against pre-existing
C-Engine infrastructure. Conclusion up front: **the PF program is an additive, recommendation-only
extension of C-Engine, not a parallel engine. No unnecessary duplication was found that requires
deletion** — the two plausible duplicates (`portfolio_replay.py`, a metrics engine) are respectively a
*distinct simulation tier* and the *canonical-new* tear-sheet math. The real work is wiring integration
seams so backtest / paper / live share one decision + accounting + risk path.

## Classification legend
REUSED · EXTENDED · INTEGRATED · NEW_REQUIRED · DUPLICATE_REQUIRING_CONSOLIDATION · BLOCKED

## Integration matrix

| Existing module (file:line) | Existing responsibility | New PF component | Integration point | Required modification | Status |
|---|---|---|---|---|---|
| `cengine/quantity.py` Quantity (Py+C++) | exact fixed-point qty | PF1 `PositionLedger`/`LedgerSnapshot` | direct import | none | **REUSED** |
| native `RiskEngine` via `NativeRiskAdapter` (`native_adapters.py:70,157`; call site `order_manager.py:424`) | sole pre-trade authority (RiskRequest→RiskResult) | PF backtester sim order path | **WRAP `NativeRiskAdapter` over a simulated `RuntimeState`** (feed sim quotes/account/positions per bar); never reconstruct `RiskRequest` | build a sim RuntimeState feeder + sim order-path gate | **NEW_REQUIRED** (native ext importable here → testable; PF today is recommendation-only) |
| `PositionBook.apply_accepted_fill` / `_apply_signed` (`portfolio.py:214,179`; seam `trade.py:2528`) | authoritative qty + cost_ticks; **no realized model** | PF1 `PositionLedger` (realized/unrealized projection) | feed the ledger the same `(order, incr_qty, fill_price_ticks, event_ns)` at `trade.py:2528`, **alongside** `apply_accepted_fill` (shadow, default-off) | add an additive default-off ledger sink at the single seam | **INTEGRATED** (seam identified) / **NEW_REQUIRED** (shadow wiring, prod-gated) |
| `portfolio_state.py` unrealized (`:142`) | account unrealized = Σ(qty·px−cost) | `PositionLedger.unrealized_ticks` | same formula, per-lifecycle | none (benign overlap) | **REUSED (concept)** |
| `cengine/alpha/portfolio_replay.py` `replay_portfolio()` (`:138`) | **Tier-1** vectorized, signal-index-driven, portfolio-wide capital accountant; no risk gate | PF Tier-2 `simulation/episode.py` `run_episode`; `backtesting/demo.py` | map as distinct tiers (Tier-1 screening vs Tier-2 event/lifecycle oracle); reuse its capital-contention accounting when screening | none (keep all three) | **REUSED** (distinct tier — NOT a duplicate) |
| `cengine/backtesting/reporting/metrics.py` | — (no prior risk-adjusted tear-sheet math existed) | canonical §16 `MetricsReport`/`compute_report` | the ONE tear-sheet engine for backtest + paper + live + GLACIAL | none | **NEW (canonical, no duplicate)** |
| `cengine/certification/gates.py` `evaluate_gates` (keys net_expectancy/profit_factor/sharpe/win_rate/max_drawdown) | economic promotion gates | `MetricsReport.to_certification_metrics()` | feed the gate ONE metrics dict from the canonical engine | add mapping method (this turn) | **INTEGRATED** |
| `cengine/persistence/schema.py` `account_snapshots` (`:37`) | stored equity schema (`*_ticks`) | PF10.5 `EquityRecord` | `EquityRecord.to_account_snapshot_row()` → existing columns | add mapping method (this turn) | **INTEGRATED** |
| `cengine/replay.py` `replay_journal` + `journal.py` `AuditJournal` | deterministic, checksummed, gap-detecting event sourcing | PF backtester historical replay + `ledger.from_events` | register a fills/execution handler that feeds the ledger | add a journal `kind`→ledger handler | **EXTENDED** (reuse) / NEW_REQUIRED (handler) |
| `cengine/instance_config.py` `resolve_instance_config` (`:113`) | account/namespace resolution (`CENGINE_ACCOUNT`) | PF backtest operating-mode account selection | call it; consume `journal_path`/`lakehouse_root` | wire into a backtest config | **NEW_REQUIRED** (reuse, not wired yet) |
| `cengine/peao/*` (policy, atlas_seam, constraint_impact) | equity-conditioned sizing + verified ATLAS seam | PF3 `TesterSizer`, PF9 `PortfolioEvaluator` | direct import; ATLAS via `live_atlas_connector` + classical fallback | none | **REUSED** (ATLAS live = BLOCKED, classical fallback works) |
| `cengine/optimization/exits/adaptive.py` `volatility_adjusted_stop` (`:55`) | ATR/vol protective stops | PF7 `ProfitProtectionPolicy` | direct import | none | **REUSED** |
| `cengine/execution.py` `AlpacaExecutionVenue`; `mock_broker.py` | live/mock broker adapters | PF `ConservativeFillModel` / future Tier-3 venue | mode-specific execution-adapter interface (sim vs paper vs live) | define a common venue protocol | **EXTENDED** (NEW_REQUIRED: common venue protocol) |
| offline RL (`cengine/learning/`; CDIA `worktree-rl`) | RL env/training | PF11 constrained RL | build on PF10 sim | — | **BLOCKED** (worktree; PF11) |
| STRIX (separate repo) | evidence/certification | PF13 | local versioned contracts where unavailable | — | **BLOCKED** (PF13) |
| GLACIAL gateway + `opsgateway` portfolio/history (`fronend` worktree; Recharts) | live equity/P&L surface (no risk metrics) | PF14 Strategy Lab + tear-sheet surface | opsgateway serves `MetricsReport`; dashboard renders tear sheets (Lightweight Charts) | extend opsgateway + resolve charting-lib | **BLOCKED** (worktree; PF14) |
| OCI ARM64 deploy | production infra | PF16 | — | — | **BLOCKED** (account02 live / oversub; PF16) |

## Unified execution architecture (§2) — status

The mode-invariant core (strategy logic, Bayesian forecasting, profit-funded management, CTE, portfolio
optimization, lifecycle, **accounting semantics**, order eligibility) is already implemented ONCE in
`cengine/profit_funded/` and consumed by the backtester. The mode-specific interfaces the directive
enumerates map cleanly: market-data source (bar source vs live stream), clock (bar index vs wall clock),
**broker/execution adapter** (`ConservativeFillModel` vs `AlpacaExecutionVenue`/`mock_broker` — needs a
common venue protocol, NEW_REQUIRED), account config (`instance_config`, REUSE), persistence namespace
(`InstanceConfig`, REUSE), and operating-mode authorization (`strategy_maturity.authorization_permits`,
REUSE). **The two seams that currently make the backtester not-yet-production-identical are: (a) the
native RiskEngine is not yet invoked in the sim path, and (b) the `PositionLedger` is not yet fed from
the production `trade.py:2528` fill seam.** Both are identified with exact call sites and are the next
integration steps (additive, default-off, prod-gated).

## No parallel engines (§6)

There is ONE accounting model (`PositionLedger`, additive to `PositionBook` which lacks realized P&L),
ONE decision interface (`CounterfactualEvaluator` + lifecycle/policies), ONE sizing policy (PEAO), ONE
risk authority (native `RiskEngine` — PF submits no orders and never reconstructs a parallel request),
and — after this turn — ONE financial-analytics engine (`reporting/metrics.py`) feeding reporting,
certification gates, and (via mapping) the existing `account_snapshots` persistence.

## Resolved this turn

1. `MetricsReport.to_certification_metrics()` — one metrics engine now satisfies tear-sheet reporting AND
   `certification/gates.evaluate_gates` (no second metrics math). Tested.
2. `EquityRecord.to_account_snapshot_row()` — PF equity records map onto the existing `account_snapshots`
   columns (no parallel equity schema). Tested.
3. Production-parity test — the backtester drives decisions through the REAL `PositionLifecycle` +
   `CounterfactualEvaluator`; identical (snapshot, context, action) yields an identical decision
   independent of operating mode (the decision layer is mode-agnostic by construction). Tested.
