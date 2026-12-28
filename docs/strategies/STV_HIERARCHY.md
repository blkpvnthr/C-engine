# STV — SuperTrend Meta-RL Strategy Hierarchy

Primary Meta-RL strategic foundation (directive). The supplied CryptoNite SuperTrend + Whale-Volume
strategy is the **starting policy, not the performance ceiling**. All levels reuse the existing
C-Engine infrastructure (lifecycle, ledger, CTE, PEAO, native risk, reservations, kernel, reporting);
no competing accounting/risk/execution systems are introduced.

| ID | Name | Nature | Status |
|----|------|--------|--------|
| STV-001 | Faithful deterministic Pine reference | immutable, parity-tested reproduction | IN_PROGRESS |
| STV-002 | Equity-conditioned SuperTrend | STV-001 + PEAO equity conditioning | NOT_STARTED |
| STV-003 | Profit-funded adaptive SuperTrend | STV-002 + UnifiedLifecyclePolicy (tester/scale/harvest/reload/protect/replace) | NOT_STARTED |
| STV-004 | Bayesian adaptive SuperTrend | STV-003 + PF8.1 admitted forecasts | NOT_STARTED (gated on admission) |
| STV-005 | Autonomous Meta-RL SuperTrend | STV-003/004 + hierarchical Meta-RL | NOT_STARTED (gated on PF11/AMRL) |

## STV-001 reference semantics (must reproduce the Pine exactly)

Entry (flat only): `flipLong AND volOK`
- `flipLong` = SuperTrend direction flips to up this bar: `dir<0 AND dir[1]>=0` (factor 3.0, ATR 10).
- `volOK` = `volume > 1.0 * SMA(volume, 20)` AND (`close >= open` when requireUpBar).

Exits (while in position, broker-average `ep`):
- TP ladder: 33% @ +2.5%, 33% @ +5.1%, 34% @ +7.5% (limit); shared stop @ −9.85%.
- `tp1Hit` latches once `high >= ep*(1+2.5%)`; `rsiArmed = not armAfterTP1 or tp1Hit`.
- RSI exit: close remainder when `crossunder(RSI(14), SMA(RSI,14))` AND armed.
- Time exit: close when bars-held ≥ 26.

Indicators required: SuperTrend (stateful bands + direction), ATR, RSI, SMA, rolling volume mean.
All must be **causal** (no same-bar look-ahead) and deterministic.

## Design decisions

- STV-001 is a pure **signal/exit reference**: it emits the same decisions the Pine strategy would,
  against C-Engine bars, verified by a parity suite (direction flips, volume filter, RSI exit, TP/SL
  ladder, time exit) on hand-constructed fixtures with known SuperTrend behavior.
- STV-003+ express the SuperTrend signals as the **entry/opportunity confidence** feeding the
  existing `UnifiedLifecyclePolicy`, so scaling/harvesting/reloading/protection come from the proven
  lifecycle — not re-implemented. The Pine TP/SL ladder becomes one protection configuration among
  the lifecycle's; STV-003 does not hard-code it.
- Parameters are versioned/bounded for STV-002+ (no unrestricted search; §8).
- Long-only; native risk authority; mandatory exits non-vetoable; no live authorization (§14).

## Parity acceptance (STV-001)
Deterministic fixtures asserting: (1) entry only on a genuine up-flip with whale volume on an up-bar;
(2) no entry when flat condition unmet; (3) TP1/TP2/TP3 partial exits at the exact levels; (4) stop
at −9.85%; (5) RSI-cross exit only when armed; (6) time exit at 26 bars; (7) causality (a bar's
signal uses only information available at/through that bar). No economic claim — reproduction only.
