# Staged Implementation Plan (M10)

Order follows the operator's §9 priority. Each stage is TDD'd, keeps `pytest -q` green, and is independently committable on `worktree-account2` (no push/merge/live/service-install without authorization).

| # | Stage | Spec refs | Key work | Gate(s) | Live/ext. blocker? |
|---|---|---|---|---|---|
| **0** | Baseline + docs | M10.1/M10.2 | FF to main, checkpoint tag, regression baseline, this doc set | G1 | none ✅ done |
| **1** | **Account config + credential isolation** | M10.3/M10.4 §2 | `cengine/instance_config.py` (immutable `InstanceConfig`, fail-closed resolver, masked repr); `CENGINE_ACCOUNT`/`--account`; explicit injection into venue/stream/scanner/warm-up; remove silent fallback; bridge canonical env | G4 | none |
| **2** | **Brokerage identity verify + ownership hardening** | M10.4 §3 | `sync_account()` capture `account_number`; startup distinctness/expected-pin gate (fail-closed); re-key `RuntimeOwnershipGuard` on verified account_number+env (T3); preserve acct01 legacy lock | G3, G18 | identity verify needs authenticated read-only `/v2/account` (paper OK) |
| **3** | **Shared runtime extraction** | M10.2 | thread `InstanceConfig` through `_engine_composition_root`/`run_engine`/`MarketEngine`/`load_native_adapters`/`build_execution_venue`; keep acct01 behavior byte-identical | G1, G5, G6 | none |
| **4** | **Functional `trade2.py`** | M10.3 | thin entry: hard-set `CENGINE_ACCOUNT=account02`, delegate to shared `main()`; `python3 trade.py` + `python3 trade2.py` both run | G2 | none |
| **5** | **Account-specific persistence** | M10.10 | derive journal/market-data/lakehouse/Mongo/locks from `InstanceConfig`; stamp `account_id`; reject cross-account load; acct01 paths preserved | G7 | none |
| **6** | **SIP/BOATS/IEX adapters + session orchestration** | M10.5/M10.6 | extend `AlpacaMarketDataStream` (heartbeat, feed-swap, provenance); session→feed controller (reuse `calendar`+`resolve_feed`); BOATS trade→1m aggregation + `feed=boats` backfill; feed failover/hysteresis | G8,G9,G10,G11,G13,G14 | **G12** (live BOATS ingestion) entitlement-blocked → mocked/replay validation |
| **7** | **Overnight eligibility integration** | M10.6.8 §7 | extend `execution_eligibility.py` (overnight/asset/order-type/TIF/extended-hours/fractional/freshness/provenance/indicator-readiness/liquidity/account-risk); native RiskEngine stays mandatory; BOATS≠auto-enable | G16 | account overnight permission verify (read-only) |
| **8** | **Multi-account concurrency validation** | M10.16 | `tests/multi_account/` + `tests/market_data/`; markers; isolated-env fixture; concurrency/fault-injection/feed-transition tests; HDF5/Metal concurrency checks | G13,G15,G19 | none (mocked) |
| **9** | **Service preparation** | M10.14 | `services/com.cengine.account02.plist` (new Label, abs WorkingDirectory, `.venv`, per-account logs/lock, KeepAlive/Throttle/ExitTimeOut); install/activate/deactivate/rollback scripts; **inert until authorized** | G17 | **install/activation requires authorization** |
| **10** | **Operational acceptance docs** | M10.18 | acceptance report, account isolation matrix (done), monitoring/CLI, emergency procedures, handoff | G20 | — |

## Gate ↔ stage map (classification to be filled with evidence)
- Independently completable now (engineering + mocked/replay): G1,G2,G3(paper),G4,G5,G6,G7,G8,G9(engineering),G10,G11,G13,G14,G15,G16,G17(prepared, inert),G18,G19,G20.
- **BLOCKED on external/authorization:** **G12** (verified actual BOATS overnight ingestion — entitlement + live auth), live SIP/BOATS entitlement confirmation, service activation, overnight order submission.

## Working discipline
- TDD per stage (write failing test → implement → green); keep full suite green.
- Commit each stage locally with a clear message (Co-Authored-By trailer); **do not push/merge**.
- Return to operator only for: genuine authorization, financial expenditure, production migration, or an unresolved account-specific risk decision (see `outstanding_decision_register.md`).
