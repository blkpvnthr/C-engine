# M10 account02 — Final Engineering Acceptance Report

**Scope:** second independently-governed C-Engine instance (`trade2.py`/account02), one
canonical codebase, session-aware SIP/BOATS/IEX market data, DuckDB-canonical persistence,
Alpaca 24/5 protocol conformance.

**Honest status:** the independently-executable engineering is **complete**, tested and green.
G11/G14 are now closed with evidence from the ACTUAL `MarketEngine.run()` loop (not only
standalone-component tests): a 17-scenario integration suite starts the real run loop with an
isolated in-memory provider connection and drives the real consumer, real orchestrator, real
ingestion boundary, real eligibility contract and real protective-exit/reconciliation tasks.
On top of the earlier G11/G14 live-loop wiring and the M10-F continuity hardening (session-aware
VWAP + ATR/strategy reseed on transition + account-neutral indicator context + evidence-backed
readiness), this tranche added the live §5/§6/§7 wiring: a transition-shed guard on the
execution path (stale/obsolete observations are shed, not routed, mid-switch) and account-neutral
per-event provenance derived at the ingestion boundary (feed/session/connection-generation/
origin/data-quality → persisted bronze `source_feed` + runtime health). **There is no remaining
independently-executable engineering item.** All operational items (live SIP/BOATS connectivity,
account distinctness, service activation, overnight execution) remain **operator-gated**. This is
**engineering** acceptance, NOT operational acceptance. G12 remains BLOCKED until real-time BOATS
ingestion is actually observed.

**Branch:** `worktree-account2` · **Baseline:** `7c1f0da` (`m10-acct02-baseline`) ·
**Pre-market-data:** `e3d23e1` (`m10-pre-marketdata`) · **Pre-runtime-wiring:** `6c6372c`
(`m10-pre-runtime-wiring` = `m10-acct02-engineering`) · **G11/G14 wiring:** `50b70bd`
(`m10-acct02-engineering-complete-local`) · **Indicator-hardened:** `0d8296e`
(`m10-acct02-indicator-hardened-local`) · **Runtime-closed:** `m10-acct02-runtime-closed-local`.
**Regression:** `1500 passed / 19 skipped / 0 failed`; focused `tests/multi_account` +
`tests/market_data` suites `236 passed`. **Lint:** all new/changed files ruff-clean (the only
`E501`s in touched files are 4 pre-existing ATPI docstrings at `trade.py:2660-2718`, commit
`83688a6d`, not mine). **Skips:** 19, unchanged from baseline — all data-absent self-skips (no
local `data/lakehouse` corpus / membership cache in the worktree). **Security:** no `.env`/
credential files tracked; no secret-like literals in new source (only dummy `PKTEST`/`sTEST`
test creds); generated artifacts (`state/`, `universe.txt`, runtime-ownership locks, `*.duckdb`)
untracked. Nothing pushed/merged; live PIDs 17177 (account01) + 48850 (qq-trader) untouched;
account01 byte-identical (every new runtime path is orchestrator-/flag-gated and getattr-guarded;
the flag-off runtime path + the inherited `test_session_decoupling` suite confirm it).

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
`dd89f91` M10.7 HDF5 · `76b1fe8` §14 clean-install · `6c6372c` §15 final report + HDF5 scope fix
· `98e415c` G11 orchestrator runtime + async driver · `621588b` G11/G14 live-loop wiring ·
`50b70bd` G11/G14 acceptance + continuity doc · `235914c` M10-F continuity capabilities ·
`0d8296e` M10-F live reseed wiring + end-to-end runtime test · (+ this tranche: live §5/§6/§7
transition-shed + account-neutral provenance + 17-scenario `MarketEngine.run()` integration suite
+ this report update).

## 2. Recovery tags
`m10-acct02-baseline` (`7c1f0da`), `m10-pre-marketdata` (`e3d23e1`), `m10-pre-runtime-wiring`
(`6c6372c`), `m10-acct02-progress`, `m10-acct02-engineering` (`6c6372c`),
`m10-acct02-engineering-complete-local` (`50b70bd`), `m10-acct02-indicator-hardened-local`
(`0d8296e`), `m10-acct02-runtime-closed-local` (this tranche). All prior tags preserved
(never moved/rewritten); each successive tag is a clean superset. Rollback:
`git reset --hard <tag>`.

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
| **G11** automated feed transitions | **E:PASS / O:BLOCKED** | controller+hysteresis+fail-closed transition SM+stream `switch_feed` + **`SessionFeedOrchestrator` auto-invoked in the live `MarketEngine` run loop** (clock-driven; connection replacement+resubscribe+stale-rejection; elective entries gated fail-closed during a transition; **indicator state reseeded at transition start** so no prior-feed smoothing survives; **bars shed from the execution path mid-transition**, `health.transition_shed_bars`; account01 off). **Runtime-loop evidence:** `test_marketengine_run_loop_integration.py` starts the REAL `MarketEngine.run()` with an isolated in-memory feed and proves: correct initial feed, clock-driven auto-transition with NO market events, stale-generation rejection, subscription restoration, eligibility suspend-during/restore-after, interrupted-transition recovery, graceful shutdown mid-transition, concurrent-runtime isolation. Plus component + feed-transition-runtime tests (`feed_transition`,`session_feed`,`session_orchestrator`,`test_marketengine_g11_wiring`,`test_marketengine_feed_transition_runtime` · `c43347a`,`9fbfb68`,`98e415c`,`621588b`,M10-F). O: live SIP↔BOATS switching with real feeds |
| **G12** actual BOATS ingestion | **BLOCKED** | real-time entitlement + live auth (operator) |
| **G13** concurrent multi-account MD | **E:PASS(mocked) / O:BLOCKED** | independent-connection design + concurrency/fault/soak suite (`test_stage8_concurrency` · `b712072`) + **two real concurrent `MarketEngine.run()` loops** with isolated feeds — a transition on one never affects the other's feed/eligibility (`test_marketengine_run_loop_integration::test_concurrent_account_runtimes_isolated`). O: live two-process + real feeds |
| **G14** provenance + indicator continuity | **E:PASS / O:BLOCKED** | account-neutral provenance contract + aggregation status + warm-up readiness + trade-date + connection-generation; `session_id` populated in the live engine on resume (`_on_feed_resumed`); provenance survives persistence/replay via the lakehouse envelope (source_feed+session_id+timestamps). **Indicator continuity HARDENED (M10-F):** session-aware VWAP keyed by `(feed,session,trade-date)`; ATR + strategy bar-window + VWAP reseeded on every transition (`_on_feed_suspended`→`atr_reseeder`/`strategies.reseed`, positions preserved, counters dropped with state); account-neutral `IndicatorContext`/`ContinuityGuard`; evidence-backed `IndicatorReadiness` + fail-closed `_feed_indicators_ready` (delayed/derived data never execution-grade) — `indicator_context`,`indicators.SessionVWAP`,`ATRTracker.reseed`,`indicator_continuity.md`. Tests: `test_session_vwap_continuity`,`test_indicator_context`,`test_atr_reseed`,`test_marketengine_feed_transition_runtime` (end-to-end reconstruction + no cross-feed contamination). **Runtime provenance wiring:** `current_provenance()` derives an account-NEUTRAL `MarketDataProvenance` at `_publish_market_event` (feed/session/connection-generation/origin/data-quality); it is stamped into the persisted bronze `source_feed` (live feed, not a static label) and surfaced via `runtime_feed_status()`; delayed/derived (`overnight`) data classifies non-execution-grade. Proven in `test_marketengine_run_loop_integration` (provenance survives ingestion→persistence; account-neutral guard; derived feed not execution-grade). No residual optimization. O: live verification |
| **G15** HDF5 archival integrity | **PASS (archival) / runtime-enable O-gated** | real writer round-trip validated: integrity, provenance, deterministic replay, account-neutral (`hdf5_validation` · `test_hdf5_validation` · `dd89f91`). Off by default in runtime |
| **G16** overnight eligibility enforcement | **PASS** | composable gates + overnight module + 24/5 order rules; BOATS≠auto-enable; native RiskEngine authoritative (`execution_eligibility`,`overnight` · `e3d23e1`,`5eafadf`). Reinforced (M10-F): non-execution-grade (derived/delayed-overnight) data can reconstruct indicator state but never establishes execution-grade readiness (`IndicatorReadiness`→`non_execution_grade_data`) |
| **G17** independent launchd service | **PASS (inert)** | template + confirm-guarded scripts, validated; not installed/activated (`deploy/launchd`,`scripts/account02_service.sh` · `df8566d`) |
| **G18** independent emergency controls | **PASS** | per-account suspend/disable preserving protective exits; account-independent (`emergency_controls` · `6dcbfb4`) |
| **G19** regression + concurrency | **E:PASS / O:live-soak BLOCKED** | 1500 regression + mocked concurrency/fault/soak (`b712072` + M10-F runtime-transition suite + 17-scenario `MarketEngine.run()` integration suite). O: live two-process soak + Metal contention |
| **G20** acceptance report | **PASS** | this report + 13 supporting docs in `reports/m10/account02/` |

**Summary:** PASS — G1,G2,G4,G5,G6,G16,G17,G18,G20 · engineering-PASS with operator-gated
operational sub-reqs — G3,G7,G8,G9,G10,**G11**,**G13**,**G14**,G15,G19 · BLOCKED — G12.
**No gate retains an unmet independently-executable engineering requirement** (G11/G14
live-loop wiring complete + real-engine-tested; G14 indicator continuity hardened in M10-F —
no residual optimization).

## 4. Engineering closure (G11/G14 — complete)
The previously-deferred item — auto-invoking the transition controller + `stream.switch_feed`
inside the live `MarketEngine` run loop with provenance — is **done** (`98e415c`,`621588b`):
`SessionFeedOrchestrator` is created + started as a clock-driven detached task behind the
`session_aware_feed` flag (account01 off → byte-identical), the fail-closed transition gate is
in the canonical eligibility contract, and real-`MarketEngine` tests verify the wiring (flag
on/off + fail-closed tick). G14 provenance survives via the populated `session_id` + lakehouse
envelope + the account-neutral contract.

**The previously-residual continuity OPTIMIZATION is now DELIVERED (M10-F indicator-hardening
tranche):** `SessionVWAP` takes a pluggable session key (`session_aware_vwap_key` →
`(feed,trading_session,trade_date)`; legacy UTC-day default preserved → account01 byte-identical);
`ATRTracker.reseed` + `DIBBStrategy.reseed` + `StrategyCoordinator.reseed` drop feed-contaminable
recursive/window state while preserving positions; the engine reseeds ALL indicators at
transition start (`_on_feed_suspended`, before the connection is touched), so the directive's
"retain smoothing merely because the counter hit its threshold" failure mode cannot occur
(counter and state are dropped together); `cengine.indicator_context` adds the account-neutral
`IndicatorContext`/`ContinuityGuard` and the evidence-backed `IndicatorReadiness`; and
`_feed_indicators_ready` is now fail-closed (resumes only after a reconstruction ran). Verified
end-to-end on a real `MarketEngine` (`test_marketengine_feed_transition_runtime.py`, 20 scenarios)
plus 17 capability tests.

**Runtime-loop closure (this tranche) — the decisive G11/G14 evidence.** Per the directive's
instruction not to mark G11/G14 PASS on standalone components alone,
`tests/multi_account/test_marketengine_run_loop_integration.py` starts the ACTUAL
`MarketEngine.run()` loop with an isolated in-memory provider connection (a `FakeStream`
exposing exactly the engine's stream surface; the native broker `startup_reconcile` and the
runtime reconciliation loop — G5/G7 concerns — are the only stubs; everything on the
market-data/transition/eligibility path is real) and exercises all 17 §9 scenarios: (1) account01
flag-off legacy path, (2) correct initial session feed, (3) clock-driven auto-transition at a
session boundary, (4) transition with NO market events, (5) obsolete-connection event rejection,
(6) subscription restoration, (7) eligibility suspended during an incomplete transition + bar
shed, (8) eligibility restored on fresh data, (9) BOATS-unavailable → derived overnight (never
IEX), (10) delayed/derived data not execution-grade, (11) provenance survives ingestion →
persistence (bronze `source_feed` live + account-neutral), (12) overlap dedup at the gate, (13)
interrupted-transition recovery, (14) protective monitoring available through a transition, (15)
account-specific emergency controls, (16) graceful shutdown mid-transition, (17) concurrent
runtime isolation. The supporting live wiring added here: a §5/§6 transition-shed guard in
`_process_bar` (mid-switch bars are shed from the execution path — indicator + routing —
counted in `health.transition_shed_bars`, archival continues independently) and §7
`current_provenance()`/`runtime_feed_status()` deriving account-neutral provenance at the
`_publish_market_event` boundary (feed/session/connection-generation/origin/data-quality),
stamped into the persisted bronze `source_feed`. All reads are flag-/orchestrator-gated and
getattr-guarded so account01 is byte-identical. **No residual engineering remains**; everything
else is OPERATIONAL/operator-gated (§6).

## 5. Cross-branch convergence plan (§9/§10)
See `persistence_overlap_and_integration.md` for the persistence line. **M10-F runtime-wiring +
indicator-hardening inventory (not yet on the integration branch):** the G11/G14 live-loop
wiring and the M10-F indicator continuity live ONLY on `worktree-account2`. Relative to
`integration/m10-persistence-on-account2` (merge-base `6c6372c`), these commits are ahead and
must be cherry-picked/merged at integration time:
- `98e415c` — session-feed orchestrator runtime component + async transition driver.
- `621588b` — wire session-aware orchestration into the live `MarketEngine` run loop (G11/G14).
- `50b70bd` — close G11/G14 acceptance + indicator-continuity doc (§8).
- `235914c` — M10-F indicator-continuity capabilities (session-aware VWAP, context, ATR reseed).
- `0d8296e` — M10-F live reseed wiring (`_on_feed_suspended` + `atr_reseeder` threaded through
  `run_engine`→`MarketEngine`; strengthened `_feed_indicators_ready`; end-to-end runtime
  transition test) → tag `m10-acct02-indicator-hardened-local`.
- `<runtime-closed commit>` — live §5/§6/§7 wiring (transition-shed guard in `_process_bar`;
  account-neutral `current_provenance()`/`runtime_feed_status()` at the ingestion boundary;
  bronze `source_feed` live-accurate) + 17-scenario `MarketEngine.run()` integration suite →
  tag `m10-acct02-runtime-closed-local`.

The integration branch is 14 commits ahead on its own DuckDB-persistence + CASPI line (merge-base
`6c6372c`); those are disjoint from the files above except `trade.py` (expect a merge-time
`trade.py` reconciliation — the orchestrator wiring block, the DIBB `vwap_session_key_fn`
construction, and `run_engine`/`MarketEngine` `atr_reseeder` plumbing). `worktree-M10` also has a
parallel DuckDB line (`DuckDBJournalStore`/`runtime_identity`/`order_store`). Recommended
merge-time convergence: adopt worktree-M10's `DuckDBJournalStore` + `order_store`; keep this
branch's 14-table operational schema + `TradingDatabase` (addendum §3) + migration util; graft
the M10-F wiring commits above; unify on one composition-root entry. **Operator-owned at
main-merge; not performed here (no cross-branch integration without authorization).**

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
6. The G11/G14 live-loop wiring + indicator reseed-on-transition are complete and real-engine
   tested; validate feed transitions on PAPER with live SIP/BOATS feeds before relying on
   automated SIP↔BOATS switching in production.

## 8. Rollback
`scripts/account02_service.sh rollback --confirm` (service); `git reset --hard m10-acct02-baseline`
(code); account02 DuckDB/state removal is non-destructive to account01 (separate namespace).
