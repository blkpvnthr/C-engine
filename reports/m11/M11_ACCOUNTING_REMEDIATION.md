# M11 — Portfolio Accounting Remediation (core: M11.0–M11.2, M11.5)

Validated checkpoint. The operator-reproduced DIA ownership-divergence defect is **fixed with a
permanent regression test**, broker reconciliation is **atomic**, and protective-exit ownership no
longer fabricates negative holdings. Isolated worktree `m11` (branch `m11-portfolio-accounting`),
based at `m11-baseline-local` (`311002c`); no production service, brokerage state, or other worktree
touched.

## Root cause (M11.1)
`PositionBook.replace_from_broker` enforced `sum(strategy_ownership) == broker.quantity`
(`cengine/portfolio.py`, old line 164). That invariant is **wrong whenever a position has exposure
not owned by any strategy** — pre-existing/broker-imported holdings, external trades, corporate
actions. Reproduction: DIA imported 2 (unattributed, owned=0) → a strategy fills +1 (total 3,
owned 1) → broker reconcile shows 3 → `sum(ownership)=1 ≠ 3` → `RuntimeError: strategy ownership
diverged from broker for DIA`. Independent of connectivity, fractional quantities, competing
processes, and duplicate delivery — as the operator established.

## Fix

### M11.1 — explicit unattributed accounting
- `Position` gains `unattributed: int`. **Invariant: `quantity == sum(strategy_quantities) +
  unattributed`.**
- Strategy ownership (`strategy_quantities`) is derived **only** from accepted fills — never
  fabricated. Unattributed is the residual established by broker import / reconciliation.
- `replace_from_broker`: `unattributed = broker_total − attributed`; reconciled total = broker total.
- **Unexplained discrepancies are NOT absorbed:** `_attributed_contained()` fails reconciliation if
  the strategy-attributed exposure (hard fill evidence) is not contained within the broker total in
  the same direction (strategies claim exposure the broker does not hold → `RuntimeError: unexplained
  ownership discrepancy`). A purely-unattributed position the broker drops reconciles to flat
  (external close); a strategy-attributed position vanishing at the broker is rejected.

### M11.2 — atomic broker reconciliation
`replace_from_broker` now builds + validates a **complete candidate snapshot** before committing; any
validation failure raises **before** mutating committed state, so a failed reconciliation leaves the
previous portfolio **entirely unchanged**. Stale-snapshot ordering (`observed_ns`) preserved.

### M11.5 — protective-exit / cross-strategy ownership
`_allocate_fill()` separates execution-routing identity from economic ownership. An **extending**
fill attributes to the routing strategy; a **reducing** fill reduces existing exposure (routing
strategy's own holding → unattributed → other strategies) instead of booking artificial
opposite-signed ownership. A protective exit closing an unattributed holding now zeroes the
unattributed (no `protective_exit = −N`), so the M11.1 containment guard is satisfied and
reconciliation stays clean. Protective exits still route through the single `OrderManager.submit`
path (native-risk gate + single-pending guard) — unchanged.

## Validation
- **Before:** `tests/test_portfolio_unattributed.py` reproduces the defect (6 failing at baseline).
- **After:** regression test green; full suite **1,766 passed / 19 skipped / 0 failed** (baseline
  1,755; net +11 new accounting tests, −0 removed, 1 reconciliation test rewritten to the corrected
  semantics — NOT merely deleted, per M11.1). Ruff clean. No native changes (no rebuild needed).
- New/updated tests: `test_portfolio_unattributed.py` (reproduction + invariant + unexplained-
  discrepancy + atomic-rollback + short + partial/full liquidation + protective-exit allocation +
  restart recovery) and `test_broker_reconciliation.py` (unattributed-lost reconciles vs
  attributed-lost rejected).
- Invariant `quantity == sum(strategy_quantities) + unattributed` asserted across all scenarios.

## Changes
- `cengine/portfolio.py`: `Position.unattributed`; `_sign`/`_reduce_toward_zero`/`_allocate_fill`
  (M11.5); `_attributed_contained` (M11.1); atomic `replace_from_broker` (M11.1/M11.2);
  `unattributed()` accessor; `positions()` copies the field.
- `tests/`: `test_portfolio_unattributed.py` (new), `test_broker_reconciliation.py` (corrected).

## Remaining M11 milestones (not in this checkpoint)
Scoped follow-ons; each is substantial and several require native rebuild / live access:
- **M11.3 typed execution acceptance** — a typed reconciliation result (accepted/status-only/
  duplicate/stale/rejected) + idempotent economic projections + durable recovery watermarks across
  PositionBook, StrategyState, native risk exposure, protective exits, metrics, audit, lakehouse.
  Large cross-consumer refactor.
- **M11.4 canonical fractional quantity accounting** — audit the full Python + **C++** pipeline;
  replace lossy int conversions with fixed-point across the native boundary + exact decimal at the
  brokerage boundary. Requires native changes + rebuild + overflow analysis. Large.
- **M11.6 decision attribution integrity** — correlation-collision correction for recommendations
  sharing a routing identity; immutable attribution + multi-strategy lineage.
- **M11.7 runtime isolation / recovery** — account-scoped exclusive execution authority (extends the
  existing `cengine/runtime_ownership.py`) + governed symbol-local quarantine. Partially present.
- **M11.8 integration certification + brokerage evidence** — full native/Python/replay/fault/
  concurrency certification across RiskEngine/Alpaca/portfolio-intelligence/audit/HDF5/lakehouse/
  learning/telemetry, and read-only brokerage retrieval to establish whether the historical DIA
  incident was this defect (needs live read-only access).
- **M11.9 convergence** — consolidated immutable release-candidate tag after the above.

## Recovery
Rollback: `git reset --hard m11-baseline-local` (`311002c`). Checkpoint tag:
`m11-accounting-remediation-local`. No production database, brokerage order/position, or active
service was modified; no risk control weakened.
