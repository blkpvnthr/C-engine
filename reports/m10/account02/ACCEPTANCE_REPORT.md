# M10 account02 — Final Engineering Acceptance Report

**Scope:** second independently-governed C-Engine instance (`trade2.py`/account02), one
canonical codebase, session-aware SIP/BOATS/IEX market data, DuckDB-canonical persistence,
Alpaca 24/5 protocol conformance.

**Honest status:** the independently-executable engineering is **complete**, tested and green —
including the previously-deferred G11/G14 live-loop wiring (now auto-invoked in the real
`MarketEngine` run loop + real-engine tested). The only remaining ENGINEERING item is one
documented, safe continuity OPTIMIZATION (VWAP/DMI (feed,session)-keying). All operational
items (live SIP/BOATS connectivity, account distinctness, service activation, overnight
execution) remain **operator-gated**. This is **engineering** acceptance, NOT operational
acceptance.

**Branch:** `worktree-account2` · **Baseline:** `7c1f0da` (`m10-acct02-baseline`) ·
**Pre-market-data:** `e3d23e1` (`m10-pre-marketdata`) · **Pre-runtime-wiring:** `6c6372c`
(`m10-pre-runtime-wiring`) · **~31 commits since baseline.**
**Regression:** `1446 passed / 19 skipped / 0 failed`; focused M10 suites `182 passed`. **Lint:** all new/changed files
ruff-clean (the 85 repo-wide `E501`s are pre-existing, e.g. `cengine/runtime/continuous.py`
had 7 at baseline). **Skips:** 19, unchanged from baseline — all data-absent self-skips (no
local `data/lakehouse` corpus / membership cache in the worktree). **Security:** no `.env`/
credential files tracked; no secret-like literals in new source; generated artifacts
(`state/`, `universe.txt`, runtime-ownership locks, `*.duckdb`) untracked. Nothing
pushed/merged; live PIDs 17177 (account01) + 48850 (qq-trader) untouched; account01
byte-identical.

Provider docs incorporated (retrieved 2026-12-02): Alpaca 24/5 trading; real-time stock
pricing data; streaming market data.

---

## 1. Commit ledger (26 since `m10-acct02-baseline`)
`c0f04bd` docs · `b5c2dcf` S1 creds · `7ee491f` S4 trade2.py · `7b94f15` S2 identity+ownership
· `dfa3fac` §2 leakage · `9976caa` DuckDB A · `b00a112` DuckDB B · `544f7e2` §4 · `8d6a583`
DuckDB C · `39272f7` S6a policy · `e3d23e1` S7 eligibility · `a38ebcc` addendum A/B +
reconciliation · `6d66bcc` S6c aggregation · `4bd5f21` S6e provenance · `df8566d` S9 service ·
`a281828` interim report · `c43347a` S6f transition SM · `9fbfb68` S6b stream feed-swap ·
`3fc7c53` S6d historical backfill · `f843424` §6 capacity · `5eafadf` addendum D/E/F ·
`4ca9c92` S5 recovery+migration · `6dcbfb4` G18 emergency · `b712072` S8 concurrency/soak ·
`dd89f91` M10.7 HDF5 · `76b1fe8` §14 clean-install · (+ this final report).

## 2. Recovery tags
`m10-acct02-baseline` (`7c1f0da`), `m10-pre-marketdata` (`e3d23e1`), `m10-acct02-progress`,
`m10-acct02-engineering` (this report). Rollback: `git reset --hard <tag>`.

---

## 3. G1–G20 final acceptance matrix
Format: **classification** — evidence (module · tests · commit). E = engineering requirement,
O = operational requirement (operator-gated).

| Gate | Class | Evidence |
|---|---|---|
| **G1** primary unaffected | **PASS** | account01 legacy paths/behavior byte-identical; `b5c2dcf`/`8d6a583` default-off; regression green; PIDs untouched |
| **G2** functional trade2.py | **PASS** | `trade2.py` · `test_trade2_entry.py` · `7ee491f` |
| **G3** distinct accounts | **E:PASS / O:BLOCKED** | E: `account_number` capture + distinctness/expected-pin, fail-closed (`execution.py`,`trade.py`,`runtime_ownership.py` · `test_account_identity`,`test_ownership_hardening` · `7b94f15`). O: live `/v2/account` check operator-gated |
| **G4** exclusive secondary creds | **PASS** | `instance_config.py` fail-closed + explicit injection + 5 negative leakage tests · `b5c2dcf`,`dfa3fac` |
| **G5** independent RiskEngine ctx | **PASS** | two-process model; native engine per-instance (audit-verified) · `7b94f15` |
| **G6** independent portfolio/exec state | **PASS** | per-process STATE/OrderManager + namespacing · `test_stage8_concurrency` |
| **G7** independent persistence/recovery | **E:PASS / O:cutover-gated** | per-account DuckDB identity+14-table schema+sink+wiring, order recovery, restart reconcile, integrity, migration util, warm-up isolation (`persistence/*`,`historical_backfill` · `test_trading_db`,`test_account_db_identity`,`test_stage5_recovery_migration` · `b00a112`,`8d6a583`,`4ca9c92`). account01 persistence preserved until authorized migration |
| **G8** SIP integration | **E:PASS / O:BLOCKED** | feed registry + policy + selection + stream feed-swap + transition SM (`feed_registry`,`session_feed`,`feed_transition`,`alpaca_stream` · `a38ebcc`,`39272f7`,`c43347a`,`9fbfb68`). O: live SIP entitlement/connectivity |
| **G9** BOATS integration | **E:PASS / O:BLOCKED(G12)** | registry (real-time vs derived), routing, deterministic trade→bar aggregation, delayed-historical backfill (`feed=boats`), feed-swap, transition, provenance · `6d66bcc`,`3fc7c53`,`9fbfb68`. O: real-time connectivity |
| **G10** IEX fallback | **E:PASS / O:BLOCKED** | SIP-session-only fallback policy + selection + stream switch (`session_feed` · `39272f7`). Never an overnight substitute |
| **G11** automated feed transitions | **E:PASS / O:BLOCKED** | controller+hysteresis+fail-closed transition SM+stream `switch_feed` + **`SessionFeedOrchestrator` auto-invoked in the live `MarketEngine` run loop** (clock-driven; connection replacement+resubscribe+stale-rejection; elective entries gated fail-closed during a transition; account01 off) — real-engine wiring tests (`feed_transition`,`session_feed`,`session_orchestrator`,`test_marketengine_g11_wiring` · `c43347a`,`9fbfb68`,`98e415c`,`621588b`). O: live SIP↔BOATS switching with real feeds |
| **G12** actual BOATS ingestion | **BLOCKED** | real-time entitlement + live auth (operator) |
| **G13** concurrent multi-account MD | **E:PASS(mocked) / O:BLOCKED** | independent-connection design + concurrency/fault/soak suite (`test_stage8_concurrency` · `b712072`). O: live two-process + real feeds |
| **G14** provenance + indicator continuity | **E:PASS / O:BLOCKED** | account-neutral provenance contract + aggregation status + warm-up readiness + trade-date + connection-generation; `session_id` populated in the live engine on resume (`_on_feed_resumed`); provenance survives persistence/replay via the lakehouse envelope (source_feed+session_id+timestamps); indicator-continuity behavior documented + readiness-gated (`indicator_continuity.md`, `_feed_indicators_ready`) — `market_provenance`,`trade_aggregation`,`historical_backfill`,`overnight`,`621588b`. Documented optimization: VWAP/DMI (feed,session)-keying (safe — strategies stay ineligible until valid). O: live verification |
| **G15** HDF5 archival integrity | **PASS (archival) / runtime-enable O-gated** | real writer round-trip validated: integrity, provenance, deterministic replay, account-neutral (`hdf5_validation` · `test_hdf5_validation` · `dd89f91`). Off by default in runtime |
| **G16** overnight eligibility enforcement | **PASS** | composable gates + overnight module + 24/5 order rules; BOATS≠auto-enable; native RiskEngine authoritative (`execution_eligibility`,`overnight` · `e3d23e1`,`5eafadf`) |
| **G17** independent launchd service | **PASS (inert)** | template + confirm-guarded scripts, validated; not installed/activated (`deploy/launchd`,`scripts/account02_service.sh` · `df8566d`) |
| **G18** independent emergency controls | **PASS** | per-account suspend/disable preserving protective exits; account-independent (`emergency_controls` · `6dcbfb4`) |
| **G19** regression + concurrency | **E:PASS / O:live-soak BLOCKED** | 1430 regression + mocked concurrency/fault/soak (`b712072`). O: live two-process soak + Metal contention |
| **G20** acceptance report | **PASS** | this report + 13 supporting docs in `reports/m10/account02/` |

**Summary:** PASS — G1,G2,G4,G5,G6,G16,G17,G18,G20 · engineering-PASS with operator-gated
operational sub-reqs — G3,G7,G8,G9,G10,**G11**,**G13**,**G14**,G15,G19 · BLOCKED — G12.
**No gate retains an unmet independently-executable engineering requirement** (G11/G14
live-loop wiring is now complete and real-engine-tested).

## 4. Engineering closure (G11/G14 — previously deferred, now complete)
The sole deferred item — auto-invoking the transition controller + `stream.switch_feed`
inside the live `MarketEngine` run loop with provenance — is **done** (`98e415c`,`621588b`):
`SessionFeedOrchestrator` is created + started as a clock-driven detached task behind the
`session_aware_feed` flag (account01 off → byte-identical), the fail-closed transition gate is
in the canonical eligibility contract, and real-`MarketEngine`-construction tests verify the
wiring (flag on/off + fail-closed tick). G14 provenance survives via the populated `session_id`
+ lakehouse envelope + the account-neutral contract; indicator continuity is documented +
readiness-gated (`indicator_continuity.md`). **Residual engineering = one documented, safe
OPTIMIZATION** (key `SessionVWAP`/DMI state by (feed, session) + reseed on transition — strategies
already stay ineligible until valid, so it is a continuity-quality improvement, not a safety
gap). Everything else remaining is OPERATIONAL/operator-gated (§6).

## 5. Cross-branch convergence plan (§9)
See `persistence_overlap_and_integration.md`. `worktree-M10` has a parallel DuckDB line
(`DuckDBJournalStore`/`runtime_identity`/`order_store`) with a file conflict on
`cengine/persistence/duckdb_journal.py` + trade.py wiring. Recommended merge-time convergence:
adopt worktree-M10's `DuckDBJournalStore` (more robust journal replica) + `order_store`; keep
this branch's 14-table operational schema + `TradingDatabase` (addendum §3) + migration util;
unify on one composition-root entry. **Operator-owned at main-merge; not performed here (no
cross-branch integration without authorization).**

## 6. Operator-gated blockers
Real-time BOATS + SIP entitlements (G8/G9/G12); one-time read-only `/v2/account` distinctness
check (G3); account01→DuckDB production migration cutover (G7); service activation (G17);
overnight order submission; live endpoint; push/merge; subscription purchase.

## 7. Operational activation checklist
1. Confirm account02 market-data entitlements (SIP daytime; real-time BOATS for overnight exec).
2. One-time read-only `/v2/account` on both credential pairs → confirm distinct account numbers;
   set `CENGINE_EXPECTED_ACCOUNT_NUMBER2`.
3. `scripts/account02_service.sh install --confirm` → `… activate --confirm` (paper first).
4. `… status`; confirm `state/account02/` DuckDB + ownership lock created.
5. Keep overnight execution DISABLED until account-specific overnight risk limits are approved
   and `overnight_authorized_fn` is explicitly enabled (BOATS connectivity never auto-enables it).
6. (When ready) complete the G11/G14 live-loop wiring; validate feed transitions on paper before
   relying on automated SIP↔BOATS switching.

## 8. Rollback
`scripts/account02_service.sh rollback --confirm` (service); `git reset --hard m10-acct02-baseline`
(code); account02 DuckDB/state removal is non-destructive to account01 (separate namespace).
