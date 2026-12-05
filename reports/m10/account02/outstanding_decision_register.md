# Outstanding Decision Register (M10)

Decisions already made (operator-accepted) vs. those still requiring operator authorization / external input. Engineering proceeds on everything not marked **BLOCKED**.

## A. Resolved (accepted) design decisions
| ID | Decision | Rationale |
|---|---|---|
| D1 | Two OS processes, one codebase (not subprocess, not engine dup) | native RiskEngine already per-instance; `STATE` singleton per-process-safe |
| D2 | `CENGINE_ACCOUNT` selector → immutable `InstanceConfig`, explicit injection, fail-closed, no cross-account fallback | §2; #1 safety hazard |
| D3 | Ownership keyed on **verified `account_number` + env** (not key_id) | §3 T3; different keys for one account must still be excluded |
| D4 | account01 paths/behavior preserved byte-for-byte; account02 namespaced | don't disrupt live PID 17177 |
| D5 | Independent per-account market-data connections now; shared-gateway interface kept for later | own data keys avoid per-key conn-limit; no redesign to add gateway |
| D6 | BOATS rides the **existing custom adapter** (extend), not a divergent `alpaca-py` stream | one canonical codebase; SDK confirms identical protocol |
| D7 | Extend `execution_eligibility.py`; BOATS connectivity ≠ overnight execution | §7; native RiskEngine stays mandatory |

## B. BLOCKED — require operator authorization or external input
| ID | Blocker | Needed from operator | Impact if unresolved |
|---|---|---|---|
| B1 | **BOATS/overnight market-data entitlement** per account (server-enforced at auth; not verifiable read-only) | confirm entitlement, or authorize a verification connection | G12 cannot pass; BOATS live ingestion unverified (engineering still delivered + mocked/replay-validated) |
| B2 | **SIP entitlement** per account | confirm which accounts hold SIP | daytime SIP primary unverified per account; IEX fallback used until confirmed |
| B3 | **Overnight message schema** (1-min bars vs trades-only on `v1beta1/boats`) | Alpaca docs confirmation | determines whether runtime trade→1m aggregation is required; built defensively regardless |
| B4 | **account02 brokerage identity** (distinct from account01) | one-time authenticated read-only `GET /v2/account` on both pairs (paper) — may be run as a gated verification step | identity-distinctness gate cannot be *empirically* confirmed (code enforces it fail-closed) |
| B5 | **Service activation** (`com.cengine.account02`) | authorization to install + `launchctl load` | service authored but remains inert |
| B6 | **Overnight order submission** | separate authorization + approved account-specific overnight risk limits | overnight execution stays disabled regardless of BOATS connectivity |
| B7 | **Live endpoint / live orders / subscription purchase / push / merge** | explicit authorization | not performed |

## C. Open engineering choices (no operator needed; will decide in-stage, documented)
| ID | Choice | Lean |
|---|---|---|
| C1 | Per-account `RiskLimits` via pybind `set_limits` vs env-config shim | start with shared defaults; add pybind `set_limits` in M10.8 if distinct limits required |
| C2 | HDF5 M10.7: single-writer-election vs per-account-root+SWMR+lock | per-account root + advisory lock + SWMR (simpler isolation; archive off by default) |
| C3 | Client-order-id prefix format | `<account_id>-<strategy>-<uuid>` |
| C4 | Per-account feed override env naming | `CENGINE_ALPACA_FEED2` / `ALPACA_TRADING_BASE_URL2` (mirror the `*2` credential convention) |

**Escalation rule:** return to the operator only for a B-row (genuine authorization, financial expenditure, production migration, or unresolved account-specific risk). Everything else proceeds autonomously.
