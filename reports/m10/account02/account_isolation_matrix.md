# Account Isolation Matrix (M10)

Deployment = **two OS processes, one codebase**. "Shared" = safe to share because immutable/stateless. "Per-account" = must be isolated; isolation mechanism noted.

| Concern | Scope | Mechanism / notes |
|---|---|---|
| Strategy math, indicators, pure scorers | **Shared** | Pure functions / frozen dataclasses — no mutable state |
| `_cengine_native` C++ extension (RiskEngine, allocator, discovery) | **Shared binary** | Immutable `.so`; each process instantiates its own engine objects (copy/move deleted, per-instance mutex) |
| Metal `cengine.metallib` | **Shared, read-only** | Immutable; version-matched to native ABI; GPU time-shared (contention only) |
| Feed resolver, event schema, calendar | **Shared** | Pure/stateless logic |
| Content-addressed model blobs; **closed** HDF5 archives | **Shared, read-only** | sha256-verified immutable artifacts |
| Alpaca credentials (key/secret) | **Per-account** | `InstanceConfig` explicit injection; account02 = KEY2/SECRET2, zero fallback |
| Brokerage endpoint + live gates | **Per-account** | `trading_base_url` on `InstanceConfig` (`ALPACA_TRADING_BASE_URL[2]`) |
| Verified brokerage `account_number` | **Per-account** | `sync_account()` capture + distinctness/expected-pin gate |
| `native_adapters.STATE` (`RuntimeState`: account/positions/quotes/reservations) | **Per-account** | Module singleton → per-process isolation (two interpreters) |
| Native C++ `RiskEngine` context | **Per-account** | One `native.RiskEngine()` per process; (future) per-account `RiskLimits` via pybind |
| `OrderManager` + client-order-id namespace | **Per-account** | Per-instance object; client-ids prefixed with account id |
| Strategy / portfolio / regime state | **Per-account** | Per-engine objects; env governance namespaced via `InstanceConfig` |
| Reconciliation + startup recovery | **Per-account** | Own venue + journal; reconcile filtered by client-id prefix |
| Audit journal (`AuditJournal`, global gapless seq) | **Per-account** | Separate `journal_path`; never share one file |
| Lakehouse (Parquet/DuckDB/registry/ATPI journal) | **Per-account** | Separate `CENGINE_LAKEHOUSE_ROOT` |
| MongoDB database | **Per-account** | `cengine` (acct01) vs `cengine_account02` |
| Runtime ownership lock | **Per-account** | `RuntimeOwnershipGuard` keyed by verified account_number + env |
| Scanner lock / `universe.txt` / `live_context` | **Per-account** | Per-account paths/lock |
| Market-data stream connection + subscriptions | **Per-account** | Independent upstream per account (own data key); shared-gateway = future option |
| Metal `gpu_worker` port 8770, `reports/` writers | **Per-account (tooling)** | Not on live loop; namespace if run concurrently |
| Process lifecycle / kill switch / emergency controls | **Per-account** | Independent launchd service + guard |
| Logs | **Per-account** | `logs/account02/` |

**Invariant:** an instance must never load another account's portfolio, credentials, pending orders, or recovery checkpoint; cross-account state load is rejected fail-closed via the stamped `account_id`.
