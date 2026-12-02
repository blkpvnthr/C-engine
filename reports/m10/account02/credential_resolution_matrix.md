# Credential Resolution Matrix (M10)

Resolved **once** at startup by `resolve_instance_config(account_id)` into an immutable `InstanceConfig`, then **injected explicitly**. Credential *values* are never printed; only `account_id` + a masked fingerprint appear in logs/reports.

| Field | account01 (`trade.py`) | account02 (`trade2.py`) | Fallback rule |
|---|---|---|---|
| Selector | `CENGINE_ACCOUNT=account01` (default) | `CENGINE_ACCOUNT=account02` (hard-set by trade2.py) | unknown id → fail-closed |
| API key | `ALPACA_API_KEY` (or `APCA_API_KEY_ID`) | `ALPACA_API_KEY2` | **account02 never falls back to account01** |
| Secret | `ALPACA_SECRET_KEY` (or `APCA_API_SECRET_KEY`) | `ALPACA_SECRET_KEY2` | missing/blank → fail-closed before any client |
| Trading endpoint | `ALPACA_TRADING_BASE_URL` (paper default) | `ALPACA_TRADING_BASE_URL2` (paper default) | live still triple-gated |
| Expected acct # | `CENGINE_EXPECTED_ACCOUNT_NUMBER` (opt) | `CENGINE_EXPECTED_ACCOUNT_NUMBER2` (opt) | mismatch → fail-closed |

## Consumers and how each becomes account-correct

| Consumer | Site (baseline `7c1f0da`) | M10 change |
|---|---|---|
| Execution venue | `native_adapters.build_execution_venue()` → `AlpacaExecutionVenue` (`cengine/execution.py:66-67`) | explicit `credentials=`/`base_url=`; remove `or os.environ` on the injected path |
| Market-data stream | `trade.py:764-781` `stream_kwargs` → `AlpacaMarketDataStream` | pass `api_key`/`api_secret` from `InstanceConfig` |
| Historical warm-up | `trade.py:1042-1048` `make_sip_fetch_fn(_k,_s)` | creds from `InstanceConfig`; feed-parameterized |
| Universe scanner | `trade.py:894-897` `scan_key`/`scan_secret` | creds from `InstanceConfig` |
| Account reconciliation | venue `sync_account`/`startup_reconcile` | inherits venue creds; capture `account_number` |
| Trade-update stream | venue `on_update` path | inherits venue creds (independent per account) |
| Runtime ownership | `trade.py:3444-3447` `account_key(endpoint,key_id)` | key on **verified account_number** + env |
| Admin commands | `resolve_credentials()` (`trade.py:3716`), `run_status`/`run_validate` | account-scoped via `InstanceConfig` |
| Recovery workflows | journal/lakehouse paths | account-namespaced; `account_id`-stamped records |

**Bridge note (§2):** the resolver also writes the selected credentials into the canonical env names for any not-yet-threaded legacy reader — a compatibility bridge, **not** the sole mechanism. In a `trade2.py` process the canonical names can only ever hold account02's values (promotion is fail-closed), so no silent account01 fallback is possible.
