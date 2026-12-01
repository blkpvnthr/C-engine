# PR (DRAFT — local only, not pushed): M9 ATPI + M9.11 runtime integration

**Branch:** `feature/m9-adaptive-temporal-pattern-intelligence` → `main`
**Commits:** `6151de6..47d4e35` (ATPI: `2323359 … 47d4e35`)
**Status:** draft prepared locally per directive §7. **Not pushed, not merged, no remote PR opened.**

## Summary
Adds the Adaptive Temporal Pattern Intelligence (ATPI) subsystem as an **advisory, shadow-only**
research + inference layer, and integrates it into the `trade.py` runtime so `python trade.py`
auto-orchestrates it. Extends M1–M8 (no new engine, risk authority, lakehouse, registry, or order
path). **Primary scientific result is negative and preserved:** no deployable economic edge; cash /
NO_TRADE dominates every active arm across all OOS splits.

## What's included
- **M9.0–M9.10 (research):** deterministic geometry + 21 patterns; point-in-time multiscale sequences
  + path/barrier/MAE-MFE/−0.5%-stop labels; genuine GPU-trained temporal autoencoder + MLX barrier /
  return-quantile models on ~37M genuine SIP bars (96 never-consumed symbols acquired under the
  existing subscription, data-role firewall); capital-constrained backtests, 5-fold purged
  walk-forward, sealed Gate-G cohort; honest verdict **NOT_CERTIFIED** (H1 rejected; AUC 0.71 is
  volatility selection, not alpha).
- **M9.11 (runtime):** ATPI wired into `MarketEngine` as detached, shadow-only, fail-isolated tasks
  (zero hot-path change); off-session research service; standalone read-only session runner;
  prediction journaling; §6 acceptance evidence.

## Safety / invariants (preserved + test-verified)
Native C++ RiskEngine sole authority; mandatory −0.5% protective exit + 5-second backstop unchanged
and independent; centralized OrderManager sole broker path; ATPI has **no** order/broker/risk surface
and fails closed; live-capital disabled; frozen economic gates `22136c42daa0c109` unchanged; NO_TRADE
preferred.

## Verification
- Full regression **1,147 tests pass** (1,070 pre-existing + 77 ATPI), 0 failures.
- `trade.py --validate` → READY; `--status` → rc 0; cold/warm model load + inference verified;
  workload isolation + recovery + session-transition evidence PASS.
- Bounded live-data shadow session: 40 predictions journaled, 0 orders.

## Reviewer notes / known limitations
- **Economic:** NOT_CERTIFIED (expected; preserved negative finding). Not for capital deployment.
- **Activation:** in-engine ATPI activates on the next clean `trade.py` start; a production engine
  (`trade.py --enforce-exits`, 6 open positions) is currently live on the account, so operator action
  is required to restart it on this code. A standalone read-only session runner is provided for today.
- **Perf:** `load_bars_fresh` scans per symbol (~1 s); shadow cadence set to 5 min; batched scan is a
  follow-up.
- **Deferred:** L1 microstructure (ATPI-12, INSUFFICIENT_DATA); independent economic certification
  (needs forward evidence — the journal begins accumulating it); Priority-1/2 models.

## Suggested merge posture
Merge as **research + shadow infrastructure** (engineering-validated), with economic claims explicitly
withheld. No change to live trading behavior by default (shadow-only).
