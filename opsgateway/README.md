# C-Engine Operational Gateway (`opsgateway`)

A lightweight, **read-only-by-default** FastAPI service that *observes* the running
C-Engine OCI trading instances (`account01` / `account02`) and exposes an authenticated
HTTP + WebSocket surface for the BLKPVNTHR.OS trading dashboard
(`os.blkpvnthr.com/engines/trading`).

## Hard safety contract

- **Off the trading critical path.** It never imports the engine composition root
  (`cengine.* → order_manager → native adapters`); it reads the same durable artifacts
  the engine already produces. A gateway crash, overload, or redeploy cannot perturb
  `trade.py` / `trade2.py`.
- **Never acquires the single-writer lease** (`RuntimeOwnershipGuard`). All broker
  access is read-only REST. It never launches a trading loop or a second engine.
- **No competing execution path.** Manual orders are *delegated* to the lease-owning
  engine via an account-scoped request inbox (below), routed through the engine's
  existing `CandidateRouter → OrderManager.submit` chokepoint.
- **No credential exposure, no shell.** Secrets are never logged or streamed
  (`redaction.py`); there is no arbitrary-command endpoint.
- **Never fabricates.** When a source is unavailable it returns an explicit
  `unavailable` / `stale` state (see `models.Envelope`).

## Data sources (all read-only)

| Surface | Source |
|---|---|
| portfolio / positions / orders / account identity | Alpaca read-only REST (stdlib `urllib`), per-account creds |
| portfolio history | Alpaca `/v2/account/portfolio/history` (never synthesized) |
| recent structured events, strategies, risk | DuckDB read-only over `data/lakehouse/cengine.duckdb` + Parquet views |
| live terminal | `journalctl` for `cengine-account01` / `cengine-account02` (redacted) |
| structured event stream | append-only `state/audit.jsonl` (sequence-aware) |
| engine status | `systemctl show` + journal tail + `warmup_progress.json` |
| host telemetry | `/proc`, `statvfs`, `git` (commit/tag) |

### Honest-null fields
`engine_state`, `broker_connectivity`, and `reconciliation_status` are emitted to the
audit journal only on transitions, and the `FEED`/`active_feed` banner is a
startup-only log line. When these are not present in the cheap read window the gateway
returns `null` (never a guessed value). `configured_feed` (from `CENGINE_ALPACA_FEED`)
and `warmup` are always available.

## Run

```bash
# additive deps into an ISOLATED venv (engine venv is left untouched)
python -m venv .venv
.venv/bin/pip install fastapi 'uvicorn' pydantic==2.14.4 duckdb==2.0.1 websockets httpx
PYTHONPATH=$PWD CENGINE_HOME=/opt/cengine .venv/bin/python -m opsgateway
```

Binds `127.0.0.1:8793` by default. In development the dashboard reaches it over the
authorized SSH tunnel (`ssh -L 8793:127.0.0.1:8793 cengine`); **public exposure
(security-list + TLS + reverse proxy) is a separate, authorization-gated step.**

## Configuration (environment)

| Var | Default | Meaning |
|---|---|---|
| `CENGINE_HOME` | `/opt/cengine` | engine install root (for path resolution) |
| `CENGINE_GATEWAY_HOST` / `_PORT` | `127.0.0.1` / `8793` | bind address |
| `CENGINE_GATEWAY_ACCOUNTS` | `account01,account02` | served accounts |
| `CENGINE_GATEWAY_SUPABASE_URL` / `_ANON_KEY` | — | Supabase JWT verification |
| `CENGINE_GATEWAY_DEV_ALLOW_ANON` | `false` | skip auth (localhost/tunnel dev only; fatal with a public bind) |
| `CENGINE_GATEWAY_ALLOWED_ORIGINS` | — | CORS allowlist (e.g. `https://os.blkpvnthr.com`) |
| `CENGINE_GATEWAY_ENABLE_ORDER_SUBMISSION` | `false` | allow manual-order inbox enqueue |
| `CENGINE_GATEWAY_ALLOW_LIVE_ORDER_SUBMISSION` | `false` | allow `account02`/live manual orders |
| Alpaca creds | — | `ALPACA_API_KEY[2]` / `ALPACA_SECRET_KEY[2]` (resolved per `accounts.py`) |

## Manual-order inbox — engine-side consumer contract (TODO, default-off)

The gateway appends idempotent requests to `<state_dir>/manual_order_inbox.jsonl`:

```json
{"request_id":"mo_<sha>","account":"account01","idempotency_key":"...",
 "enqueued_ns":..., "status":"enqueued",
 "order":{"symbol":"SPY","side":"buy","qty":1,"notional":null,"type":"market",
          "time_in_force":"day","limit_price":null,"stop_price":null,"extended_hours":false},
 "source":"dashboard-order-editor"}
```

To make manual orders live, the engine (which owns the lease) must, at the top of its
loop, drain new inbox records and route each through the existing
`CandidateRouter.route → OrderManager.submit` chokepoint, treating `request_id` as an
idempotency token (so a redelivery never double-submits), then append the outcome back.
This keeps risk/eligibility/idempotency/reconciliation authoritative in one place.
Until that consumer is wired and paper-verified, submission stays disabled.
`symbol == "CANCEL"` with `idempotency_key == "cancel:<order_id>"` encodes a cancel.
```
```
