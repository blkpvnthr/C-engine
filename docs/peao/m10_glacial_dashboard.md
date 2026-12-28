# PEAO-M10 — GLACIAL Gateway & Dashboard

**Status: CONTRACT + ASSEMBLER COMPLETE on `main` (genuine telemetry only). Gateway route + React
panel wiring are WORKTREE-blocked (the gateway `opsgateway/` and `dash/` live on the
`worktree-auth`/`worktree-fronend` branches, not `main`).**

Module: `cengine/peao/telemetry.py`. Tests: `tests/test_peao_telemetry.py` — **5 passing**.
Artifact: `reports/peao/m10_panel_payloads.json`.

## 1. The contract + assembler

`build_peao_panel(account_id, attribution, active_policy, lifecycle_stage, optimization)` assembles
the account-scoped **Portfolio Equity Optimizer** panel payload from genuine PEAO artifacts (M1
attribution, M2 active policy, M4 optimization result, M7 lifecycle stage). Every field is
`{status, value}` where `status ∈ {ok, unavailable, insufficient_evidence, pending}`.

**Directive §13 honesty is enforced in code:** missing data is `unavailable` /
`insufficient_evidence` with `value: null` — **never a synthetic production metric**. The panel
fields map to the directive's dashboard components: current equity, time-weighted return, capital
utilization, max drawdown, execution fill-rate, observations, active policy version, resolved
policy, lifecycle stage, optimization status.

## 2. Genuine payloads (`reports/peao/m10_panel_payloads.json`)

| field | account01 (genuine) | account02 (data-blocked) |
|---|---|---|
| current_equity | ok · \$10,059.30 | **insufficient_evidence · null** |
| time_weighted_return | ok · +0.593% | insufficient_evidence · null |
| capital_utilization | ok · 7.29% | insufficient_evidence · null |
| max_drawdown | ok · −0.27% | insufficient_evidence · null |
| execution_fill_rate | ok · 0.101% | insufficient_evidence · null |
| active_policy_version | ok · 1 | unavailable · null |
| resolved_policy | ok · {weight 0.0999, 7 positions, util 1.0} | unavailable · null |
| lifecycle_stage | ok · candidate | unavailable · null |
| optimization_status | pending | pending |

account02's data-blocked state renders honestly as `insufficient_evidence` across the board — no
synthetic fill. This is exactly the §13 contract.

## 3. Worktree-blocked wiring (honest)

- **Gateway route** — the read-only FastAPI gateway `opsgateway/app.py` + `sources.py` live on
  the worktree branches, not `main`. The new endpoints (`GET /api/trading/{account}/peao/panel`,
  `.../peao/attribution`, `.../peao/surface`) and a `LakehouseReader`-backed source method that
  calls `build_peao_panel` are specified by this contract but must be added on the gateway branch.
- **React panel** — the `dash/` frontend (also worktree-only) renders the panel; the TS mirror of
  this payload goes in `dash/src/features/trading/api/types.ts`, preserving GLACIAL's design
  system. The `{status,value}` shape maps directly to "unavailable/pending/insufficient" UI states.
- Because the gateway is read-only and off the trading critical path, this attaches with zero risk
  to `trade.py`/`trade2.py` execution once the branches are integrated.

## 4. Conclusion

The data contract and the genuine, honesty-preserving assembler are complete and tested on `main`.
The visible dashboard requires integrating the gateway/frontend worktree branches — a deliberate,
honest external blocker, not a stub. No synthetic production metric is ever emitted.
