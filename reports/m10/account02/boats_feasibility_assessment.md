# BOATS / Overnight Feed — Feasibility Assessment (M10.6)

**Verdict [V]:** PLUMBED with **real, SDK-documented endpoints**, but with **zero overnight-specific behavior**. BOATS engineering is a **mandatory deliverable** completed with mocked/replay validation even while live connectivity is entitlement-blocked.

## What already works [V]
- `market_data/feed.py`: `FEED_PATHS` maps `boats→v1beta1/boats`, `overnight→v1beta1/overnight`; `build_url` → `wss://stream.data.alpaca.markets/v1beta1/{boats,overnight}` (+ sandbox host). Round-trips through `resolve_feed`/`feed_from_url`; URL/name mismatch is a hard `FeedConfigurationError`.
- **URLs are real** — they match `alpaca-py 0.45.0` `DataFeed.BOATS`("Blue Ocean, overnight US trading data")/`OVERNIGHT`, which builds `…/v1beta1/{feed}` and supports **live streaming** (`StockDataStream`: trades/quotes/minute+updated+daily bars/trading statuses) and **REST historical** (`StockBarsRequest(feed=BOATS)`), with the **same auth/subscribe wire protocol** as SIP/IEX.
- Provenance already correct: `alpaca-boats`/`alpaca-overnight` labels; `is_consolidated=False`.
- Custom `AlpacaMarketDataStream` (websockets-based) connects/auths/subscribes/resubscribes/reconnects generically; it would reach boats/overnight **by URL alone** (no feed branching required for the wire protocol).

## Gaps vs a production BOATS adapter [R]
| Capability | Today | Gap |
|---|---|---|
| Connect/auth | generic, works by URL | clear operator message when BOATS entitlement absent |
| Subscribe trades/quotes/bars | union + per-channel | **UNKNOWN if overnight emits 1-min `b` bars**; if not, bars channel is empty |
| Heartbeat/staleness | `heartbeat_timeout` accepted but **unused**; relies on ws ping/pong | add explicit liveness watchdog (sparse overnight feed) |
| Trade→1m aggregation | **none** (only 1m→5m `BarAggregator`) | build trade→1m aggregator if overnight is trades-only |
| Backfill | SIP-only hardcoded (`make_sip_fetch_fn` feed="sip"), gated to SIP | add `feed=boats` REST backfill (SDK `StockBarsRequest` or parameterized fetcher) |
| Freshness gate | `max_feed_age_ns`=180s | per-session/relaxed overnight budget |
| Session→feed switch | none (feed frozen at startup) | session controller + stream feed-swap (M10.5/M10.6.2) |
| Session gate | regular-hours only, feed-blind | overnight-session window + eligibility (M10.6.8/§7) |
| Tests | none for boats/overnight | resolution/connect/auth/subscribe/sparse-liveness/aggregation (mock socket) |

## Design decision [R]
**Extend the existing custom `AlpacaMarketDataStream`** (one canonical codebase, existing event-bus/provenance/subscription/health wiring) rather than introduce `alpaca-py`'s `StockDataStream` as a divergent second data path. The SDK confirms the protocol, so no new wire protocol is needed; the missing work is heartbeat, aggregation/backfill, session-awareness, provenance, overnight eligibility, and tests. `alpaca-py`'s `data_timeout` watchdog + reconnect ladder are referenced as the model for the heartbeat addition.

## Hard blockers (external / authorization-gated) [B]
1. **BOATS/overnight market-data entitlement** on account01 and account02 — UNKNOWN; server-enforced at auth; not verifiable read-only.
2. **Overnight message schema** — does `v1beta1/boats|overnight` emit server-side 1-min `b` bars or trades-only? UNKNOWN; needs Alpaca real-time docs. Determines whether the trade→bar aggregator is required at runtime.
3. **Sandbox coverage** of `v1beta1/boats` — UNKNOWN.
4. **No authorization to live-test** — confirming real connect/subscribe/data-flow would hit a brokerage endpoint; prohibited until authorized.

## Overnight execution eligibility (M10.6.8 / §7) — explicitly separate
BOATS connectivity **must not** auto-enable overnight order submission. Before any overnight order: verify account overnight permission, asset overnight eligibility, supported order types/TIF, extended-hours config, fractional restrictions, buying power, quote freshness/spread/liquidity, and **native C++ RiskEngine approval**. Overnight risk policies (max overnight exposure/concentration/notional/spread/quote-age, session loss controls) are **account-specific, documented, and require approval** — never arbitrary defaults.
