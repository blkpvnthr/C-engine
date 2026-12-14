# Manual-Order Bridge — dashboard → engine (integration contract)

Lets the dashboard Order Editor submit **paper** orders that flow through the engine's
**existing** `OrderManager.submit` chokepoint (risk → venue → reconciliation) — never a
competing broker path, never a second writer. Default-OFF. Activation requires an
authorized engine restart + paper verification (see below).

## Components (built + TDD-verified, decoupled from the engine)

| File | Role | Tests |
|---|---|---|
| `opsgateway/orders.py::ManualOrderInbox` | gateway WRITES idempotent requests to `<state_dir>/manual_order_inbox.jsonl` | gateway suite |
| `manual_order_consumer.py::ManualOrderConsumer` | engine DRAINS inbox: dedup (append-only outbox, survives restart), account-scope, live-gate, error capture | `tests/test_manual_order_consumer.py` (9) |
| `manual_order_intent.py::build_order_intent` | request → canonical `OrderIntent` (MARKET + integer shares only; rejects limit/stop/fractional/notional with `UnsupportedManualOrder`); `client_order_id = request_id` → 2nd idempotency layer at OrderManager | `tests/test_manual_order_intent.py` (10) |

The inbox path matches the gateway's `AccountRuntime.inbox_path`:
`account01 → ./state/manual_order_inbox.jsonl`, `account02 → ./state/account02/manual_order_inbox.jsonl`
— i.e. `InstanceConfig.state_dir / "manual_order_inbox.jsonl"`.

## Wiring snippet for `trade.py` (apply under authorization)

Add inside the engine composition / run setup, where the `OrderManager` instance and the
running event loop are available (see the composition root ~`trade.py:830-885`; the
`OrderManager` is the object `CandidateRouter` holds as `self._orders`). Guard it so the
default path is byte-for-byte unchanged and any failure can NEVER stop trading:

```python
import os, asyncio, time, logging
# NOTE: import inside the guard so a default-off engine never even imports the bridge.
def _maybe_start_manual_order_bridge(order_manager, instance_config, loop):
    flag = os.environ.get("CENGINE_ENABLE_MANUAL_ORDER_INBOX", "").strip().lower()
    if flag not in {"1", "true", "yes", "on"}:
        return None  # DEFAULT: bridge is inert; engine behaves exactly as before
    try:
        from pathlib import Path
        from manual_order_consumer import ManualOrderConsumer
        from manual_order_intent import build_order_intent, UnsupportedManualOrder

        inbox = Path(instance_config.state_dir) / "manual_order_inbox.jsonl"
        is_paper = "paper-api.alpaca.markets" in instance_config.trading_base_url
        allow_live = os.environ.get("CENGINE_ALLOW_LIVE_MANUAL_ORDERS", "").lower() in {"1","true","yes","on"}

        def _submit(req):
            # Rejected intents (limit/stop/fractional) surface as a consumer 'error' outcome.
            intent = build_order_intent(req, created_ns=time.time_ns())
            fut = asyncio.run_coroutine_threadsafe(order_manager.submit(intent), loop)
            managed = fut.result(timeout=30)   # OrderManager runs native risk + venue submit
            return {"client_order_id": getattr(managed, "client_order_id", req.request_id)}

        consumer = ManualOrderConsumer(inbox, instance_config.account_id, _submit,
                                       is_paper=is_paper, allow_live=allow_live)

        async def _loop():
            interval = float(os.environ.get("CENGINE_MANUAL_ORDER_POLL_S", "3"))
            while True:
                await asyncio.sleep(interval)
                try:
                    # drain() is sync file I/O → run off the hot loop in the default executor
                    await loop.run_in_executor(None, consumer.drain)
                except Exception:  # noqa: BLE001 — the bridge must never stop trading
                    logging.getLogger("trade").exception("manual-order drain failed")

        task = loop.create_task(_loop())
        logging.getLogger("trade").info("manual-order bridge ACTIVE account=%s paper=%s allow_live=%s",
                                        instance_config.account_id, is_paper, allow_live)
        return task
    except Exception:  # noqa: BLE001 — a bridge setup failure must not affect trading
        logging.getLogger("trade").exception("manual-order bridge failed to start; continuing without it")
        return None
```

Call it once with the real objects, keeping the handle for graceful shutdown:
```python
self._manual_order_bridge = _maybe_start_manual_order_bridge(order_manager, instance_config, asyncio.get_running_loop())
```

## Enable + verify (authorization-gated)

1. **Paper only, account01:** set `CENGINE_ENABLE_MANUAL_ORDER_INBOX=1` on `cengine-account01`
   (leave `CENGINE_ALLOW_LIVE_MANUAL_ORDERS` unset). Restart account01 (a controlled
   transition — confirm the writer lease hands over cleanly; acct01 is paper, so no
   real-money risk).
2. Gateway: set `CENGINE_GATEWAY_ENABLE_ORDER_SUBMISSION=1` (keep
   `CENGINE_GATEWAY_ALLOW_LIVE_ORDER_SUBMISSION=0`).
3. From the dashboard Order Editor submit a **market** paper order (e.g. 1 share). Verify:
   - inbox gets the request; the engine drains it (outbox outcome `routed`);
   - the order appears in Recent Orders with a broker-confirmed lifecycle (not a faked fill);
   - re-submitting the same idempotency key does NOT double-submit (outbox + OrderManager dedup);
   - limit/stop/fractional/notional are rejected with a clear reason (not silently dropped).
4. **Live (account02) stays OFF** until a separate explicit authorization — it needs
   `allow_live` AND the engine's own 3 live gates, and account02 currently fails its live
   endpoint gate by design.

## Automated-test safety
Automated tests NEVER place live orders: the consumer live-gate + `is_paper` detection
refuse live routing without explicit `allow_live`, and the unit tests inject a fake
`submit` (no broker). Do not run the enable steps against a live account in CI.
