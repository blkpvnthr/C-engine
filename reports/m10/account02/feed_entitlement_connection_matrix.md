# Feed Entitlement & Connection Matrix (M10.5)

Feeds resolve through the single `market_data/feed.py:resolve_feed` (feed derived from URL; provenance can't drift). Hosts: live `stream.data.alpaca.markets`, sandbox `stream.data.sandbox.alpaca.markets`.

| Feed | wss path | Role (policy) | `is_consolidated` | Subscription cap | Entitlement |
|---|---|---|---|---|---|
| `iex` (default) | `iex` | **Fallback** (supported sessions) | No | 30 (`MARKET_SCAN_MAX_SUBSCRIPTIONS`) | included (free) |
| `sip` | `sip` | **Primary daytime** equities | Yes | 250 (feed-aware in `from_env`) | **[B]** paid; per-account UNKNOWN |
| `delayed_sip` | `delayed_sip` | daytime (delayed) | Yes | 250 | varies |
| `boats` | `v1beta1/boats` | **Primary overnight** (Blue Ocean ATS) | No | UNKNOWN | **[B]** per-account UNKNOWN |
| `overnight` | `v1beta1/overnight` | derived overnight | No | UNKNOWN | **[B]** per-account UNKNOWN |
| crypto | (crypto stream) | **24/7 continuous** | n/a | per crypto entitlement | separate |

## Session → feed policy (target, M10.5.1)

| Session (ET) | Primary | Fallback |
|---|---|---|
| Overnight ~20:00–04:00 | **BOATS** | verified overnight-eligible feed only |
| Pre-market ~04:00–09:30 | **SIP** | IEX (when supported) |
| Regular 09:30–16:00 | **SIP** | IEX |
| After-hours ~16:00–20:00 | **SIP** | IEX (when supported) |
| Weekend / holiday | calendar-aware; no assumed equity coverage | — |
| Crypto | crypto feed | supported alternative |

## Connection model
- **Independent per-account upstream connections** (each account authenticates with its *own* data key → no per-key concurrent-connection-limit collision; `AlpacaConnectionLimitError`/406 is fatal, so a shared key would be unsafe). [A]
- Adapter + distribution interfaces are shaped so a **shared single-producer gateway** can be introduced later (dedup upstream, independent downstream consumers, ref-counted subscriptions, position-symbol preservation) **without redesigning either runtime**.

## Unknowns / assumptions (must verify before relying on independent connections)
- **[B]** whether account01 and account02 each hold SIP and BOATS entitlements (server-enforced at auth; not verifiable read-only).
- **[B]** exact per-key concurrent-connection and symbol-subscription limits per feed.
- **[B]** whether a market-data subscription on one account may be redistributed to the other (**do not assume**; do not purchase).
- **[A]** IEX is *not* a guaranteed overnight substitute for BOATS; US equities are *not* continuously tradable 24/7; SIP/BOATS/IEX volumes are **not** combined as equivalent coverage.
