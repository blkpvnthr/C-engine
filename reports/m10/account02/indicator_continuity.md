# Indicator Continuity Across Feed Transitions (§8 / G14)

Documents how each indicator behaves across the session-aware feed transitions
(SIP↔BOATS↔IEX, derived-overnight, delayed-historical backfill) and how execution safety is
preserved. **Safety invariant:** affected strategies remain execution-INELIGIBLE until their
required data/indicator state is valid — enforced by the transition eligibility gate
(`feed_transition_in_progress`), the freshness gate (`_await_feed_fresh`, fail-closed), the
indicator-readiness hook (`_feed_indicators_ready`), the per-account `WarmupTracker`, and the
overnight/execution-grade eligibility checks — **not** by assuming indicator state is valid.

## Per-indicator behavior

| Indicator | State across a transition | Continuity strategy | New warm-up after transition? |
|---|---|---|---|
| **SMA** (`indicators.sma`) | pure function of a bar window | reconstructs from the window; no cross-session state | needs ≥period bars on the new feed |
| **Momentum / ROC** | pure over a lookback | reconstructs from lookback bars | needs ≥lookback bars |
| **Wilder DMI / ADX** (`indicators.wilder_dmi`) | pure over the strategy's bar deque (`maxlen=need+5`) | **reseed delivered:** `DIBBStrategy.reseed` drops the bar window on a transition, so DMI/ADX recompute from the new feed only | yes — treated as new warm-up on a feed change |
| **ATR** (`ATRTracker`) | recursive (Wilder smoothing) | **reseed delivered:** `ATRTracker.reseed(symbol=None)` drops `_prev_close/_window/_atr`; invoked by the engine on every transition (`_on_feed_suspended` → `atr_reseeder`) | yes |
| **Bollinger Bands** | SMA + rolling stddev over a window | reconstructs from the window (reset with the strategy bar window on transition) | needs ≥period bars |
| **VWAP** (`SessionVWAP`) | cumulative, pluggable session key | **session-aware delivered:** when the orchestration flag is on, DIBB uses `session_aware_vwap_key` → `(feed, trading_session, trade_date)`, so SIP/BOATS/IEX/derived-overnight VWAPs stay distinct and never span a true session boundary; account01 keeps the legacy UTC-day key (byte-identical) | reset on transition; accumulates within one feed+session |
| **Candlestick recognition** | per-bar / short window | reconstructs | minimal |
| **Regime (amps/regime_engine)** | hysteresis state | advisory only (routes nothing to execution); reconstructs over observations | n/a (advisory) |
| **DIBB strategy** | per-symbol bars/VWAP/positions | `reseed(symbol=None)` clears bar windows + session VWAP, **preserves positions**; inherits the DMI/BB/VWAP behavior above | yes on a feed change |

## Continuity mechanisms delivered
- **Transition reseed (M10-F §5/§8):** at transition START (coordinator step 1, while
  execution eligibility is already suspended) the engine's `_on_feed_suspended` drops the
  feed-contaminable recursive state — `StrategyCoordinator.reseed()` clears every strategy's
  bar window + session VWAP (positions preserved), and `atr_reseeder(None)` clears all ATR
  smoothing. This clears the observation **counters** too, so the directive's failure mode
  ("retain previous-feed smoothing merely because the target-feed counter reached its
  threshold") cannot occur: the counter and the recursive state are dropped together.
- **Account-neutral indicator context (§3):** `cengine.indicator_context.IndicatorContext`
  describes WHICH market data a computation is over (symbol, feed, timeframe, trading session,
  trade date, connection generation, data quality) — never which account consumes it.
  `ContinuityGuard` flags when the continuity epoch changes (feed/timeframe/session/trade-date)
  and recursive state must reseed.
- **Evidence-backed readiness (§7):** `_feed_indicators_ready(feed)` is fail-closed — it
  resumes only after a reconstruction has actually run for the transition (not an unconditional
  `True`); the per-indicator contract (`IndicatorReadiness`: compatible feed/timeframe,
  sufficient compatible observations, recursive initialization, current connection generation,
  execution-grade data quality) is realized downstream as each strategy's window-fill + the
  None-ATR volatility-sizing fallback. Delayed/derived data can reconstruct state but can never
  establish execution-grade readiness (`non_execution_grade_data`).
- **Warm-up isolation:** `WarmupTracker` (per `(account, symbol)`) + delayed-historical BOATS
  backfill (`feed=boats`) reconstruct history before a feed is relied upon; a symbol stays
  ineligible until it has enough valid observations (no IEX substitution for overnight).
- **No feed blending:** the trade→bar aggregator is per-feed; `assert_feed_consistency`
  (archive) refuses to combine feeds; the connection-generation guard (`accept_event`) rejects
  obsolete-connection events so a torn-down feed cannot keep contaminating state after a switch.
- **Provenance:** `MarketDataProvenance` + the populated `session_id` (`_on_feed_resumed`) +
  the lakehouse envelope's `source_feed`/`session_id`/timestamps carry feed/session/origin
  through persistence and replay (account-neutral).

## Validation (M10-F §9)
- `tests/market_data/test_session_vwap_continuity.py` — legacy UTC-day default preserved;
  session-aware key separates feeds, resets on session boundary, accumulates within a
  feed+session, overnight legs share the trade-date key.
- `tests/market_data/test_indicator_context.py` — context is account-neutral; VWAP key distinct
  per feed+session; continuity guard detects epoch/timeframe change; readiness requires ALL
  conditions with the correct reason codes.
- `tests/multi_account/test_atr_reseed.py` — reseed clears recursive state; reference-
  equivalence (no cross-feed contamination); symbol-scoped; legacy no-reseed unchanged.
- `tests/multi_account/test_marketengine_feed_transition_runtime.py` — **end-to-end** on a REAL
  MarketEngine: a driven transition reseeds the real engine-wired ATR + strategy windows + VWAP,
  preserves positions, clears the monotonic guard, reconstructs ATR with no cross-feed
  contamination, increments the connection generation + rejects stale events, restores
  eligibility only after the full lifecycle, keeps exits ungated, drives the clock tick
  (regular→SIP, closed→suspend), and leaves account01 (flag-off) byte-identical.
- `tests/multi_account/test_marketengine_run_loop_integration.py` — drives the ACTUAL
  `MarketEngine.run()` loop (real consumer + orchestrator + ingestion boundary) with an isolated
  in-memory feed: a bar arriving mid-transition is **shed from the execution path**
  (`health.transition_shed_bars`) while archival continues, and after resume bars rebuild the
  indicators on the new feed; account-neutral provenance (feed/session/connection-generation/
  data-quality) is derived at ingestion and carried into the persisted bronze `source_feed`;
  delayed/derived (`overnight`) data is classified non-execution-grade.
