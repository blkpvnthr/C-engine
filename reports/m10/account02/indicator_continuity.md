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
| **Wilder DMI / ADX** (`indicators.wilder_dmi`) | recursive (deques `maxlen=need+5`) | state spans the deque; a feed change should seed a fresh window to avoid blending feeds | yes — treat as new warm-up on a feed change |
| **ATR** (`ATRTracker`) | recursive (Wilder smoothing) | same as DMI — reseed on feed change | yes |
| **Bollinger Bands** | SMA + rolling stddev over a window | reconstructs from the window | needs ≥period bars |
| **VWAP** (`SessionVWAP`) | cumulative, keyed by UTC-day | **current limitation:** resets on the UTC-day boundary (19:00 ET), mid-overnight; it does not key by (feed, trading-session) | documented optimization below |
| **Candlestick recognition** | per-bar / short window | reconstructs | minimal |
| **Regime (amps/regime_engine)** | hysteresis state | advisory only (routes nothing to execution); reconstructs over observations | n/a (advisory) |
| **DIBB strategy** | per-symbol bars/VWAP/positions | inherits VWAP + DMI behavior above | yes on a feed change |

## Continuity mechanisms delivered
- **Readiness gating:** `_feed_indicators_ready(feed)` is invoked inside the fail-closed
  transition lifecycle; execution resumes only when it (and freshness + reconcile) pass.
- **Warm-up isolation:** `WarmupTracker` (per `(account, symbol)`) + delayed-historical BOATS
  backfill (`feed=boats`) reconstruct history before a feed is relied upon; a symbol stays
  ineligible until it has enough valid observations (no IEX substitution for overnight).
- **No feed blending:** the trade→bar aggregator is per-feed; `assert_feed_consistency`
  (archive) refuses to combine feeds; provenance records the source feed per observation.
- **Provenance:** `MarketDataProvenance` + the populated `session_id` (`_on_feed_resumed`) +
  the lakehouse envelope's `source_feed`/`session_id`/timestamps carry feed/session/origin
  through persistence and replay (account-neutral).

## Documented optimization (safe, not a safety gap)
`SessionVWAP` currently resets on the UTC calendar day, not on true regular/overnight session
boundaries, and DMI/ATR deques can span a feed change. This is a **continuity-quality**
improvement, not a safety hole: on a feed transition the engine suspends elective execution
and the readiness/warm-up gates hold strategies ineligible until valid data accrues on the new
feed, so a mid-session VWAP reset or a spanning DMI window cannot authorize a trade on blended
state. The recommended refinement is to key `SessionVWAP._state` and the DMI/ATR deques by
`(symbol, feed, trading_session_id)` and reseed on transition — a focused indicators change,
deferred as it touches the shared signal path and is an optimization beyond the §8 safety +
documentation requirement.
